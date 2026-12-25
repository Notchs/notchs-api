"""A customer's rewards: their points at each place, what they can claim, and what happened to
their claims. Their own data only.

Also the "reward ready" line in the reply to a scan: a free reply to the customer's own message
(README, "WhatsApp"), never a message we start.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.common.dependencies import PaginationParams
from app.common.schemas import PaginatedResponse
from app.common.time import ist_date
from app.modules.rewards.models import POINTS_PER_VISIT, RedemptionStatus, Reward
from app.modules.rewards.redemptions import my_redemption_out, status_now
from app.modules.rewards.repository import RewardRepository
from app.modules.rewards.schemas import (
    MyPlaceOut,
    MyRewardsOut,
    PlaceRewardOut,
    RewardHistoryOut,
    visits_needed,
)
from app.modules.users.models import User
from app.modules.venues.models import Venue, VenueStatus


def claimable_place(venue: Venue) -> bool:
    return (
        venue.rewards_enabled
        and venue.status == VenueStatus.COUNTER_LIVE
        and venue.deleted_at is None
    )


def place_reward_out(reward: Reward, points: int, can_claim_here: bool) -> PlaceRewardOut:
    is_ready = reward.is_on and points >= reward.points_needed
    return PlaceRewardOut(
        reward_code=reward.reward_code,
        name=reward.name,
        points_needed=reward.points_needed,
        is_paused=not reward.is_on,
        is_ready=is_ready,
        visits_to_go=visits_needed(max(0, reward.points_needed - points)),
        can_claim=is_ready and can_claim_here,
    )


class CustomerRewardsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = RewardRepository(session)

    async def places(self, user: User, now: datetime | None = None) -> MyRewardsOut:
        """Every place where they have a counted Notch, with their points there."""
        now = now or datetime.now(UTC)
        visits = await self.repository.counted_visits_by_venue(user.id)
        if not visits:
            return MyRewardsOut(ready_count=0, places=[])
        ids = list(visits)
        used = await self.repository.used_points_by_venue(user.id, now)
        today = await self.repository.notched_venues_on(user.id, ist_date(now))
        rewards: dict[uuid.UUID, list[Reward]] = {}
        for reward in await self.repository.live_rewards_of(ids):
            rewards.setdefault(reward.venue_id, []).append(reward)
        waiting = {
            row[0].venue_id: my_redemption_out(row[0], row[1], row[2], now)
            for row in await self.repository.waiting_codes_of(user.id, now)
        }

        places = []
        for venue, area_name in await self.repository.venues_with_area(ids):
            points = max(0, visits[venue.id] * POINTS_PER_VISIT - used.get(venue.id, 0))
            open_here = claimable_place(venue)
            shown = rewards.get(venue.id, []) if venue.rewards_enabled else []
            items = [
                place_reward_out(reward, points, open_here and venue.id in today)
                for reward in shown
            ]
            ready = [item for item in items if item.is_ready] if open_here else []
            ahead = [item for item in items if not item.is_paused and not item.is_ready]
            places.append(
                MyPlaceOut(
                    venue_code=venue.venue_code,
                    venue_name=venue.name,
                    area_name=area_name,
                    category=venue.category,
                    visits=visits[venue.id],
                    points=points,
                    on_notchs=venue.status == VenueStatus.COUNTER_LIVE,
                    rewards_enabled=venue.rewards_enabled,
                    notched_today=venue.id in today,
                    rewards=items,
                    ready_reward=max(ready, key=lambda r: r.points_needed, default=None),
                    next_reward=min(ahead, key=lambda r: r.points_needed, default=None),
                    waiting=waiting.get(venue.id),
                )
            )
        places.sort(key=lambda p: (p.ready_reward is None, -p.points, p.venue_name))
        ready_count = sum(1 for place in places if place.ready_reward is not None)
        return MyRewardsOut(ready_count=ready_count, places=places)

    async def history(
        self, user: User, pagination: PaginationParams, now: datetime | None = None
    ) -> PaginatedResponse[RewardHistoryOut]:
        """Their finished claims, newest first: given, or points back with the reason."""
        now = now or datetime.now(UTC)
        rows, total = await self.repository.history_of(
            user.id, now, offset=pagination.offset, limit=pagination.size
        )
        items = []
        for redemption, reward, venue in rows:
            status, _ = status_now(redemption, now)
            items.append(
                RewardHistoryOut(
                    **my_redemption_out(redemption, reward, venue, now).model_dump(),
                    result="given" if status == RedemptionStatus.GIVEN else "returned",
                )
            )
        return PaginatedResponse.build(items, total, pagination.page, pagination.size)


async def newly_ready_reward(
    session: AsyncSession, user_id: uuid.UUID, venue: Venue, now: datetime | None = None
) -> Reward | None:
    """The best reward this place's latest Notch just made ready, for the scan reply. None when
    nothing became ready with it (so the line isn't repeated at every visit)."""
    if not claimable_place(venue):
        return None
    repository = RewardRepository(session)
    visits, _ = await repository.counted_visits_of(user_id, venue.id)
    used = await repository.used_points_of(user_id, venue.id, now or datetime.now(UTC))
    points = visits * POINTS_PER_VISIT - used
    before = points - POINTS_PER_VISIT
    just_ready = [
        reward
        for reward in await repository.live_rewards_of([venue.id])
        if reward.is_on and before < reward.points_needed <= points
    ]
    return max(just_ready, key=lambda r: r.points_needed, default=None)


async def waiting_count(session: AsyncSession, venue_id: uuid.UUID) -> int:
    """Codes waiting at the counter now: the dashboard's "1 code waiting" badge."""
    return await RewardRepository(session).waiting_count(venue_id, datetime.now(UTC))
