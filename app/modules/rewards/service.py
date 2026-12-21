"""Rewards at each place: venues suggest and switch rewards, the Notchs team reviews them and
switches rewards on for a venue. Every change goes into the audit log.

Points at a place are worked out from real rows: POINTS_PER_VISIT for each counted Notch there,
less given rewards and codes still waiting there (rewards/redemptions.py). A balance never shows
below zero.
"""

import uuid
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.common.dependencies import PaginationParams
from app.common.schemas import PaginatedResponse
from app.common.time import IST, ist_date
from app.core.logging import get_logger
from app.modules.audit.service import Actor, record
from app.modules.rewards.exceptions import (
    RewardNotFoundException,
    RewardNotLiveException,
    RewardNotPendingException,
    RewardNotRejectedException,
    RewardsNotEnabledException,
    RewardsVenueNotFoundException,
    TooManyPendingException,
)
from app.modules.rewards.models import (
    MAX_PENDING,
    POINTS_PER_VISIT,
    Reward,
    RewardStatus,
)
from app.modules.rewards.repository import RewardRepository
from app.modules.rewards.schemas import (
    AccessRequestOut,
    AccessRequestRow,
    AdminRewardOut,
    RewardIn,
    RewardOut,
    RewardRules,
    RewardsMonthOut,
    VenueRewardsOut,
    VenueRewardsStateOut,
    visits_needed,
)
from app.modules.venues.models import Venue

logger = get_logger(__name__)

# "Close to a reward": this many points or fewer from the next reward that is on.
CLOSE_TO_REWARD_POINTS = 10
MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
# The fields of a suggestion, for the audit log.
SUGGESTION_FIELDS = ("name", "points_needed", "cost_rupees", "daily_limit", "note")


def reward_out(reward: Reward, given_this_month: int = 0) -> RewardOut:
    return RewardOut(
        reward_code=reward.reward_code,
        name=reward.name,
        points_needed=reward.points_needed,
        visits_needed=visits_needed(reward.points_needed),
        cost_rupees=reward.cost_rupees,
        daily_limit=reward.daily_limit,
        note=reward.note,
        status=RewardStatus(reward.status),
        is_on=reward.is_on,
        given_this_month=given_this_month,
        switched_at=reward.switched_at,
        sent_at=reward.sent_at,
        reviewed_at=reward.reviewed_at,
        review_note=reward.review_note,
    )


def admin_reward_out(reward: Reward, venue_code: str, venue_name: str, enabled: bool):
    return AdminRewardOut(
        **reward_out(reward).model_dump(),
        venue_code=venue_code,
        venue_name=venue_name,
        venue_rewards_enabled=enabled,
    )


def _fields(reward: Reward, names: tuple[str, ...]) -> dict[str, Any]:
    return {name: getattr(reward, name) for name in names}


def _when(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def close_to_reward(balances: list[int], rewards_on: list[int]) -> int:
    """Customers whose next reward that is on is CLOSE_TO_REWARD_POINTS or fewer away."""
    count = 0
    for balance in balances:
        above = [points for points in rewards_on if points > balance]
        if above and min(above) - balance <= CLOSE_TO_REWARD_POINTS:
            count += 1
    return count


class RewardService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = RewardRepository(session)

    # --- venue --------------------------------------------------------------------------

    async def overview(self, venue_id: uuid.UUID, now: datetime | None = None) -> VenueRewardsOut:
        venue = await self._venue(venue_id)
        now = now or datetime.now(UTC)
        today = ist_date(now)
        first_day = date(today.year, today.month, 1)
        rewards = await self.repository.rewards_of(venue_id)
        visits = await self.repository.counted_visits_since(venue_id, first_day)
        given = await self.repository.given_since(
            venue_id, datetime.combine(first_day, time.min, tzinfo=IST)
        )
        balances = await self.balances(venue_id, now)
        rewards_on = [r.points_needed for r in rewards if r.status == RewardStatus.LIVE and r.is_on]
        return VenueRewardsOut(
            rewards_enabled=venue.rewards_enabled,
            access_requested_at=venue.rewards_requested_at,
            month=f"{today.year:04d}-{today.month:02d}",
            month_name=MONTH_NAMES[today.month - 1],
            rules=RewardRules(),
            this_month=RewardsMonthOut(
                visits=visits,
                rewards_given=sum(count for count, _ in given.values()),
                points_spent=sum(points for _, points in given.values()),
                points_earned=visits * POINTS_PER_VISIT,
            ),
            points_customers_hold=sum(balances.values()),
            customers_close_to_reward=close_to_reward(list(balances.values()), rewards_on),
            rewards=[reward_out(reward, given.get(reward.id, (0, 0))[0]) for reward in rewards],
        )

    async def balances(self, venue_id: uuid.UUID, now: datetime) -> dict[uuid.UUID, int]:
        """Each customer's points at this venue that they can still spend: POINTS_PER_VISIT per
        counted Notch, less given rewards and codes still waiting. Never below zero: after a
        removed Notch the next visits fill the gap first."""
        visits = await self.repository.counted_visits_per_customer(venue_id)
        used = await self.repository.used_points_per_customer(venue_id, now)
        return {
            user_id: max(0, count * POINTS_PER_VISIT - used.get(user_id, 0))
            for user_id, count in visits.items()
        }

    async def suggest(self, venue_id: uuid.UUID, body: RewardIn, who: Actor) -> Reward:
        """A new reward, waiting for the Notchs team."""
        venue = await self._venue(venue_id, for_update=True)  # the pending cap holds under races
        self._check_enabled(venue)
        await self._check_pending_cap(venue_id)
        reward = Reward(
            venue_id=venue_id,
            status=RewardStatus.PENDING,
            sent_at=datetime.now(UTC),
            **body.model_dump(),
        )
        self.session.add(reward)
        await self.session.flush()
        await record(
            self.session,
            who,
            "reward.suggested",
            "rewards",
            reward.reward_code,
            after=_fields(reward, SUGGESTION_FIELDS),
        )
        logger.info("Venue %s suggested reward %s", venue.venue_code, reward.reward_code)
        return reward

    async def send_again(
        self, venue_id: uuid.UUID, reward_code: str, body: RewardIn, who: Actor
    ) -> Reward:
        """A turned-down reward, edited and sent back to the team."""
        venue = await self._venue(venue_id, for_update=True)
        reward = await self._reward_of(venue_id, reward_code)
        if reward.status != RewardStatus.REJECTED:
            raise RewardNotRejectedException()
        self._check_enabled(venue)
        await self._check_pending_cap(venue_id)
        before = _fields(reward, (*SUGGESTION_FIELDS, "status", "review_note"))
        for name, value in body.model_dump().items():
            setattr(reward, name, value)
        reward.status = RewardStatus.PENDING
        reward.sent_at = datetime.now(UTC)
        # The old review stays in the audit log.
        reward.review_note = None
        reward.reviewed_at = None
        reward.reviewed_by_admin_id = None
        await self.session.flush()
        await record(
            self.session,
            who,
            "reward.sent_again",
            "rewards",
            reward.reward_code,
            before=before,
            after=_fields(reward, (*SUGGESTION_FIELDS, "status")),
        )
        logger.info("Venue %s sent reward %s again", venue.venue_code, reward.reward_code)
        return reward

    async def switch(self, venue_id: uuid.UUID, reward_code: str, is_on: bool, who: Actor):
        """Switch an approved reward on or off. Switching it to what it already is changes
        nothing."""
        venue = await self._venue(venue_id)
        reward = await self._reward_of(venue_id, reward_code)
        if reward.status != RewardStatus.LIVE:
            raise RewardNotLiveException()
        if reward.is_on == is_on:
            return reward
        if is_on:
            self._check_enabled(venue)  # switching off always works
        reward.is_on = is_on
        reward.switched_at = datetime.now(UTC)
        await self.session.flush()
        await record(
            self.session,
            who,
            "reward.switched",
            "rewards",
            reward.reward_code,
            before={"is_on": not is_on},
            after={"is_on": is_on},
        )
        logger.info(
            "Venue %s switched reward %s %s",
            venue.venue_code,
            reward.reward_code,
            "on" if is_on else "off",
        )
        return reward

    async def request_access(self, venue_id: uuid.UUID, who: Actor) -> AccessRequestOut:
        """ "Ask for early access". Asking again keeps the first time."""
        venue = await self._venue(venue_id, for_update=True)
        if venue.rewards_requested_at is None and not venue.rewards_enabled:
            venue.rewards_requested_at = datetime.now(UTC)
            await self.session.flush()
            await record(
                self.session,
                who,
                "venue.rewards_requested",
                "venues",
                venue.venue_code,
                after={"rewards_requested_at": _when(venue.rewards_requested_at)},
            )
            logger.info("Venue %s asked for rewards", venue.venue_code)
        return AccessRequestOut(
            rewards_enabled=venue.rewards_enabled, access_requested_at=venue.rewards_requested_at
        )

    # --- Notchs team --------------------------------------------------------------------

    async def for_review(
        self, status: RewardStatus, pagination: PaginationParams
    ) -> PaginatedResponse[AdminRewardOut]:
        rows, total = await self.repository.for_review(
            status, offset=pagination.offset, limit=pagination.size
        )
        items = [admin_reward_out(row[0], row[1], row[2], row[3]) for row in rows]
        return PaginatedResponse.build(items, total, pagination.page, pagination.size)

    async def approve(self, reward_code: str, who: Actor) -> AdminRewardOut:
        """Live, and off until the venue switches it on."""
        reward, venue = await self._pending(reward_code)
        reward.status = RewardStatus.LIVE
        reward.is_on = False
        self._reviewed(reward, who)
        await self.session.flush()
        await record(
            self.session,
            who,
            "reward.approved",
            "rewards",
            reward.reward_code,
            before={"status": RewardStatus.PENDING.value},
            after={"status": reward.status},
        )
        logger.info("Admin %s approved reward %s", who.id, reward.reward_code)
        return admin_reward_out(reward, venue.venue_code, venue.name, venue.rewards_enabled)

    async def turn_down(self, reward_code: str, note: str, who: Actor) -> AdminRewardOut:
        reward, venue = await self._pending(reward_code)
        reward.status = RewardStatus.REJECTED
        reward.review_note = note
        self._reviewed(reward, who)
        await self.session.flush()
        await record(
            self.session,
            who,
            "reward.turned_down",
            "rewards",
            reward.reward_code,
            before={"status": RewardStatus.PENDING.value},
            after={"status": reward.status, "review_note": note},
        )
        # The note is the team's own text: stored, not logged.
        logger.info("Admin %s turned down reward %s", who.id, reward.reward_code)
        return admin_reward_out(reward, venue.venue_code, venue.name, venue.rewards_enabled)

    async def access_requests(
        self, pagination: PaginationParams
    ) -> PaginatedResponse[AccessRequestRow]:
        venues, total = await self.repository.access_requests(
            offset=pagination.offset, limit=pagination.size
        )
        items = [
            AccessRequestRow(
                venue_code=venue.venue_code,
                venue_name=venue.name,
                venue_status=venue.status,
                access_requested_at=venue.rewards_requested_at,
            )
            for venue in venues
        ]
        return PaginatedResponse.build(items, total, pagination.page, pagination.size)

    async def switch_venue(
        self, venue_code: str, enabled: bool, who: Actor
    ) -> VenueRewardsStateOut:
        """Switch rewards on or off for a venue. Off keeps its rewards; customers just can't
        claim them."""
        venue = await self.repository.venue_by_code(venue_code, for_update=True)
        if venue is None:
            raise RewardsVenueNotFoundException()
        if venue.rewards_enabled != enabled:
            venue.rewards_enabled = enabled
            await self.session.flush()
            await record(
                self.session,
                who,
                "venue.rewards_switched",
                "venues",
                venue.venue_code,
                before={"rewards_enabled": not enabled},
                after={"rewards_enabled": enabled},
            )
            logger.info(
                "Admin %s switched rewards %s for venue %s",
                who.id,
                "on" if enabled else "off",
                venue.venue_code,
            )
        return VenueRewardsStateOut(
            venue_code=venue.venue_code,
            venue_name=venue.name,
            rewards_enabled=venue.rewards_enabled,
            access_requested_at=venue.rewards_requested_at,
        )

    # --- helpers ------------------------------------------------------------------------

    async def _venue(self, venue_id: uuid.UUID, *, for_update: bool = False) -> Venue:
        venue = await self.repository.venue(venue_id, for_update=for_update)
        if venue is None:
            raise RewardsVenueNotFoundException()
        return venue

    async def _reward_of(self, venue_id: uuid.UUID, reward_code: str) -> Reward:
        reward = await self.repository.reward_of(venue_id, reward_code, for_update=True)
        if reward is None:
            raise RewardNotFoundException()
        return reward

    async def _pending(self, reward_code: str) -> tuple[Reward, Venue]:
        found = await self.repository.reward_with_venue(reward_code, for_update=True)
        if found is None:
            raise RewardNotFoundException()
        if found[0].status != RewardStatus.PENDING:
            raise RewardNotPendingException()
        return found

    async def _check_pending_cap(self, venue_id: uuid.UUID) -> None:
        if await self.repository.pending_count(venue_id) >= MAX_PENDING:
            raise TooManyPendingException()

    @staticmethod
    def _check_enabled(venue: Venue) -> None:
        if not venue.rewards_enabled:
            raise RewardsNotEnabledException()

    @staticmethod
    def _reviewed(reward: Reward, who: Actor) -> None:
        reward.reviewed_at = datetime.now(UTC)
        reward.reviewed_by_admin_id = who.id
