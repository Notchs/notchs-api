"""Claiming a reward and checking its code at the counter.

A customer claims a reward at a place where they have a counted Notch today. Their points there
are locked and they get a 4-digit code for 10 minutes. Staff type it in: a valid code shows what
to hand over, then they give it (the points are spent) or reject it (the points come back). A
code nobody uses expires and its points come back. Removing the customer's Notch there, or
deleting their account, cancels their waiting codes.

Safety:
- Claims lock the reward's row (the daily limit) and then the customer's row (their balance),
  so two taps at once can't overspend or pass the limit. A second tap gets the same code.
- Codes are unique among a place's waiting codes (a partial unique index); a clash is retried.
- Wrong codes are limited per place and per venue login in Redis, and codes are compared with
  `hmac.compare_digest`. A code only works at the place it was claimed for.
- Give and reject lock the claim's row and work once; repeating the same one changes nothing.
- The counter sees a guest number, the visit number here and "customer since", never who the
  customer is.
"""

import hmac
import secrets
import uuid
from datetime import UTC, datetime, time

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.time import IST, ist_date
from app.core import rate_limit
from app.core.logging import get_logger
from app.modules.audit.service import Actor, record
from app.modules.rewards.exceptions import (
    CodeClosedException,
    CodeExpiredException,
    CodeWaitingException,
    DailyLimitReachedException,
    NoFreeCodeException,
    NotchTodayNeededException,
    NotEnoughPointsException,
    PlaceUnavailableException,
    RedemptionNotFoundException,
    RewardNotFoundException,
    RewardPausedException,
    TooManyWrongCodesException,
)
from app.modules.rewards.models import (
    CODE_LENGTH,
    CODE_LIFETIME,
    POINTS_PER_VISIT,
    Redemption,
    RedemptionRejectReason,
    RedemptionStatus,
    RewardStatus,
)
from app.modules.rewards.repository import RewardRepository
from app.modules.rewards.schemas import (
    CodeCheckOut,
    MyPlaceRewardsOut,
    MyRedemptionOut,
    MyRewardOut,
    MyRewardsOut,
    RedemptionOut,
    VenueRedemptionsOut,
    visits_needed,
)
from app.modules.users.models import User
from app.modules.venue_insights.repository import InsightsRepository
from app.modules.venues.models import VenueMember, VenueStatus

logger = get_logger(__name__)

# Wrong codes allowed in WRONG_CODE_WINDOW_SECONDS, per place and per venue login. 10,000 codes
# and 20 guesses: about 1 in 500 to hit a waiting code by chance in a window.
WRONG_CODES_PER_VENUE = 20
WRONG_CODES_PER_LOGIN = 10
WRONG_CODE_WINDOW_SECONDS = 15 * 60
# Tries to find a code not in use at the place before giving up.
CODE_TRIES = 20


def start_of_day(now: datetime) -> datetime:
    """Midnight in India today, as an aware time."""
    return datetime.combine(ist_date(now), time.min, tzinfo=IST)


def status_now(redemption: Redemption, now: datetime) -> tuple[RedemptionStatus, datetime | None]:
    """The status as it is now: a waiting code past its time is expired, even before its row is
    updated."""
    if redemption.status == RedemptionStatus.WAITING and redemption.expires_at <= now:
        return RedemptionStatus.EXPIRED, redemption.expires_at
    return RedemptionStatus(redemption.status), redemption.closed_at


def redemption_out(
    redemption: Redemption, reward_code: str, reward_name: str, now: datetime
) -> RedemptionOut:
    status, closed_at = status_now(redemption, now)
    return RedemptionOut(
        redemption_code=redemption.redemption_code,
        code=redemption.code,
        guest_number=redemption.guest_number,
        reward_code=reward_code,
        reward_name=reward_name,
        points=redemption.points,
        status=status,
        claimed_at=redemption.created_at,
        expires_at=redemption.expires_at,
        visit_number_here=redemption.visit_number_here,
        customer_since=redemption.customer_since,
        balance_before=redemption.balance_before,
        balance_after=redemption.balance_before - redemption.points,
        reject_reason=redemption.reject_reason,
        closed_at=closed_at,
    )


def new_code() -> str:
    return f"{secrets.randbelow(10**CODE_LENGTH):0{CODE_LENGTH}d}"


class RedemptionService:
    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self.session = session
        self.redis = redis
        self.repository = RewardRepository(session)

    # --- customers ----------------------------------------------------------------------

    async def claim(
        self, user: User, reward_code: str, who: Actor, now: datetime | None = None
    ) -> tuple[MyRedemptionOut, bool]:
        """Lock the points and make a code. Returns the claim and whether it is new (a second
        tap for the same reward gets the code already waiting)."""
        now = now or datetime.now(UTC)
        found = await self.repository.reward_with_venue(reward_code, for_update=True)
        # Customers only ever see live rewards: anything else is simply not there.
        if found is None or found[0].status != RewardStatus.LIVE:
            raise RewardNotFoundException()
        reward, venue = found

        # One claim at a time per customer: their balance can't be read twice.
        await self.session.execute(select(User.id).where(User.id == user.id).with_for_update())
        await self.repository.expire_stale(venue.id, now)
        waiting = await self.repository.waiting_of(user.id, venue.id, now)
        if waiting is not None:
            if waiting.reward_id != reward.id:
                raise CodeWaitingException()
            # Their code still works, even if the reward was paused since.
            return self._mine(waiting, reward, venue, now), False

        if (
            not venue.rewards_enabled
            or venue.status != VenueStatus.COUNTER_LIVE
            or venue.deleted_at is not None
        ):
            raise PlaceUnavailableException()
        if not reward.is_on:
            raise RewardPausedException()
        if not await self.repository.notched_on(user.id, venue.id, ist_date(now)):
            raise NotchTodayNeededException()

        visits, first_day = await self.repository.counted_visits_of(user.id, venue.id)
        balance = visits * POINTS_PER_VISIT - await self.repository.used_points_of(
            user.id, venue.id, now
        )
        if balance < reward.points_needed:
            raise NotEnoughPointsException()
        if reward.daily_limit is not None:
            claimed = await self.repository.claimed_since(reward.id, start_of_day(now), now)
            if claimed >= reward.daily_limit:
                raise DailyLimitReachedException()

        guest_number = (await InsightsRepository(self.session).guest_numbers(venue.id))[user.id]
        taken = {row[0].code for row in await self.repository.waiting_at(venue.id, now)}
        for _ in range(CODE_TRIES):
            code = new_code()
            if code in taken:
                continue
            redemption = Redemption(
                venue_id=venue.id,
                reward_id=reward.id,
                user_id=user.id,
                code=code,
                points=reward.points_needed,
                status=RedemptionStatus.WAITING,
                expires_at=now + CODE_LIFETIME,
                guest_number=guest_number,
                visit_number_here=visits,
                customer_since=first_day,
                balance_before=balance,
            )
            try:
                async with self.session.begin_nested():
                    self.session.add(redemption)
                    await self.session.flush()
            except IntegrityError:
                # Another customer got the same code at this moment: try another.
                taken.add(code)
                continue
            break
        else:
            raise NoFreeCodeException()

        await self.session.refresh(redemption)  # created_at from the database
        await record(
            self.session,
            who,
            "redemption.claimed",
            "reward_redemptions",
            redemption.redemption_code,
            after={"reward": reward.reward_code, "points": redemption.points},
        )
        logger.info(
            "Customer %s claimed reward %s at venue %s (%s)",
            user.id,
            reward.reward_code,
            venue.venue_code,
            redemption.redemption_code,
        )
        return self._mine(redemption, reward, venue, now), True

    async def mine(
        self, user: User, redemption_code: str, now: datetime | None = None
    ) -> MyRedemptionOut:
        """One of the customer's own claims: the passport checks it for the result."""
        row = await self.repository.redemption_of_user(user.id, redemption_code)
        if row is None:
            raise RedemptionNotFoundException()
        return self._mine(row[0], row[1], row[2], now or datetime.now(UTC))

    async def my_rewards(self, user: User, now: datetime | None = None) -> MyRewardsOut:
        """The rewards the customer can see, at each place where they have a counted Notch,
        with their points there. Read only: claiming stays in `claim`, which checks again."""
        now = now or datetime.now(UTC)
        visits = await self.repository.my_visits_per_venue(user.id, ist_date(now))
        rows = await self.repository.claimable_rewards_at(list(visits))
        waiting = {
            redemption.venue_id: (redemption, reward, venue)
            for redemption, reward, venue in await self.repository.my_waiting(user.id, now)
        }
        if not rows and not waiting:
            return MyRewardsOut(places=[])
        used = await self.repository.my_used_points_per_venue(user.id, now)
        limited = [reward.id for reward, _ in rows if reward.daily_limit is not None]
        claimed = await self.repository.claimed_today_per_reward(limited, start_of_day(now), now)

        def place_of(venue) -> MyPlaceRewardsOut:
            count, notched_today = visits.get(venue.id, (0, False))
            code = waiting.get(venue.id)
            return MyPlaceRewardsOut(
                venue_code=venue.venue_code,
                venue_name=venue.name,
                points=max(0, count * POINTS_PER_VISIT - used.get(venue.id, 0)),
                counted_visits=count,
                notched_today=notched_today,
                rewards=[],
                waiting=self._mine(*code, now) if code else None,
            )

        places: dict[uuid.UUID, MyPlaceRewardsOut] = {}
        for reward, venue in rows:
            place = places.get(venue.id)
            if place is None:
                place = places[venue.id] = place_of(venue)
            sold_out = (
                reward.daily_limit is not None and claimed.get(reward.id, 0) >= reward.daily_limit
            )
            to_go = max(0, reward.points_needed - place.points)
            place.rewards.append(
                MyRewardOut(
                    reward_code=reward.reward_code,
                    name=reward.name,
                    points_needed=reward.points_needed,
                    visits_needed=visits_needed(reward.points_needed),
                    points_to_go=to_go,
                    sold_out_today=sold_out,
                    can_claim=(
                        to_go == 0
                        and place.notched_today
                        and not sold_out
                        and place.waiting is None
                    ),
                )
            )
        # A code still works after its reward is paused: keep showing it.
        for venue_id, (_, _, venue) in waiting.items():
            if venue_id not in places:
                places[venue_id] = place_of(venue)
        return MyRewardsOut(
            places=sorted(places.values(), key=lambda place: place.venue_name.lower())
        )

    @staticmethod
    def _mine(redemption, reward, venue, now: datetime) -> MyRedemptionOut:
        status, closed_at = status_now(redemption, now)
        return MyRedemptionOut(
            redemption_code=redemption.redemption_code,
            code=redemption.code,
            reward_code=reward.reward_code,
            reward_name=reward.name,
            venue_code=venue.venue_code,
            venue_name=venue.name,
            points=redemption.points,
            status=status,
            claimed_at=redemption.created_at,
            expires_at=redemption.expires_at,
            reject_reason=redemption.reject_reason,
            closed_at=closed_at,
        )

    # --- the counter --------------------------------------------------------------------

    async def today(self, venue_id: uuid.UUID, now: datetime | None = None) -> VenueRedemptionsOut:
        now = now or datetime.now(UTC)
        await self.repository.expire_stale(venue_id, now)
        rows = await self.repository.claimed_at_venue_since(venue_id, start_of_day(now))
        items = [redemption_out(row[0], row[1], row[2], now) for row in rows]
        waiting = sum(1 for item in items if item.status == RedemptionStatus.WAITING)
        return VenueRedemptionsOut(redemptions=items, waiting_count=waiting)

    async def check(
        self, member: VenueMember, code: str, now: datetime | None = None
    ) -> CodeCheckOut:
        """valid, expired (ran out today) or unknown. Only this place's codes. Wrong codes are
        limited; an expired real code is not a wrong guess."""
        now = now or datetime.now(UTC)
        keys = (
            (f"rl:reward_code:venue:{member.venue_id}", WRONG_CODES_PER_VENUE),
            (f"rl:reward_code:login:{member.id}", WRONG_CODES_PER_LOGIN),
        )
        for key, limit in keys:
            if await rate_limit.is_limited(self.redis, key, limit=limit):
                raise TooManyWrongCodesException()

        await self.repository.expire_stale(member.venue_id, now)
        for redemption, reward_code, name in await self.repository.waiting_at(member.venue_id, now):
            if hmac.compare_digest(redemption.code, code):
                out = redemption_out(redemption, reward_code, name, now)
                return CodeCheckOut(result="valid", redemption=out)
        for redemption, reward_code, name in await self.repository.expired_at(
            member.venue_id, start_of_day(now)
        ):
            if hmac.compare_digest(redemption.code, code):
                out = redemption_out(redemption, reward_code, name, now)
                return CodeCheckOut(result="expired", redemption=out)

        for key, limit in keys:
            await rate_limit.hit(
                self.redis, key, limit=limit, window_seconds=WRONG_CODE_WINDOW_SECONDS
            )
        # The code is what someone typed: not logged.
        logger.info("Wrong reward code at venue %s", member.venue_id)
        return CodeCheckOut(result="unknown")

    async def give(
        self, member: VenueMember, redemption_code: str, who: Actor, now: datetime | None = None
    ) -> RedemptionOut:
        """Hand the item over: the points are spent. Giving it twice changes nothing."""
        now = now or datetime.now(UTC)
        redemption, reward_code, name = await self._open(
            member, redemption_code, now, RedemptionStatus.GIVEN
        )
        if redemption.status == RedemptionStatus.WAITING:
            redemption.status = RedemptionStatus.GIVEN
            redemption.closed_at = now
            redemption.decided_by_member_id = member.id
            await self.session.flush()
            await record(
                self.session,
                who,
                "redemption.given",
                "reward_redemptions",
                redemption.redemption_code,
                before={"status": RedemptionStatus.WAITING.value},
                after={"status": redemption.status, "points": redemption.points},
            )
            logger.info("Venue member %s gave %s", member.id, redemption.redemption_code)
        return redemption_out(redemption, reward_code, name, now)

    async def reject(
        self,
        member: VenueMember,
        redemption_code: str,
        reason: RedemptionRejectReason,
        who: Actor,
        now: datetime | None = None,
    ) -> RedemptionOut:
        """Refuse it, with a reason: the points come back. Rejecting it twice changes nothing."""
        now = now or datetime.now(UTC)
        redemption, reward_code, name = await self._open(
            member, redemption_code, now, RedemptionStatus.REJECTED
        )
        if redemption.status == RedemptionStatus.WAITING:
            redemption.status = RedemptionStatus.REJECTED
            redemption.reject_reason = reason
            redemption.closed_at = now
            redemption.decided_by_member_id = member.id
            await self.session.flush()
            await record(
                self.session,
                who,
                "redemption.rejected",
                "reward_redemptions",
                redemption.redemption_code,
                before={"status": RedemptionStatus.WAITING.value},
                after={"status": redemption.status, "reject_reason": reason.value},
            )
            logger.info(
                "Venue member %s rejected %s (%s)", member.id, redemption.redemption_code, reason
            )
        return redemption_out(redemption, reward_code, name, now)

    # --- helpers ------------------------------------------------------------------------

    async def _open(
        self,
        member: VenueMember,
        redemption_code: str,
        now: datetime,
        decision: RedemptionStatus,
    ) -> tuple[Redemption, str, str]:
        """The claim, locked, with its reward's code and name, if it is still waiting or already
        got this same decision."""
        found = await self.repository.redemption_of_venue(member.venue_id, redemption_code)
        if found is None:
            raise RedemptionNotFoundException()
        redemption, reward_code, name = found
        status, _ = status_now(redemption, now)
        if status in (decision, RedemptionStatus.WAITING):
            return redemption, reward_code, name
        if status == RedemptionStatus.EXPIRED:
            raise CodeExpiredException()
        raise CodeClosedException()


async def cancel_waiting_codes(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    venue_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> int:
    """A Notch was removed (one place) or the account deleted (everywhere): waiting codes are
    cancelled and their points come back."""
    cancelled = await RewardRepository(session).cancel_waiting(
        user_id, now or datetime.now(UTC), venue_id=venue_id
    )
    if cancelled:
        logger.info("Cancelled %s waiting reward codes of customer %s", cancelled, user_id)
    return cancelled
