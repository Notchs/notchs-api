"""Data access for rewards. Visits are read only as counts per customer, never who they are."""

import uuid
from collections.abc import Sequence
from datetime import date
from typing import Any

from sqlalchemy import Row, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.rewards.models import Reward, RewardStatus
from app.modules.scans.models import Visit, VisitStatus
from app.modules.venues.models import Venue


class RewardRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- venues -------------------------------------------------------------------------

    async def venue(self, venue_id: uuid.UUID, *, for_update: bool = False) -> Venue | None:
        query = select(Venue).where(Venue.id == venue_id, Venue.deleted_at.is_(None))
        if for_update:
            query = query.with_for_update()
        return (await self.session.execute(query)).scalar_one_or_none()

    async def venue_by_code(self, venue_code: str, *, for_update: bool = False) -> Venue | None:
        query = select(Venue).where(Venue.venue_code == venue_code, Venue.deleted_at.is_(None))
        if for_update:
            query = query.with_for_update()
        return (await self.session.execute(query)).scalar_one_or_none()

    async def access_requests(self, *, offset: int, limit: int) -> tuple[Sequence[Venue], int]:
        """Venues that asked for rewards and don't have them yet, oldest request first."""
        where = (
            Venue.rewards_requested_at.is_not(None),
            Venue.rewards_enabled.is_(False),
            Venue.deleted_at.is_(None),
        )
        total = await self.session.scalar(select(func.count()).select_from(Venue).where(*where))
        rows = await self.session.scalars(
            select(Venue)
            .where(*where)
            .order_by(Venue.rewards_requested_at, Venue.id)
            .offset(offset)
            .limit(limit)
        )
        return rows.all(), total or 0

    # --- rewards ------------------------------------------------------------------------

    async def rewards_of(self, venue_id: uuid.UUID) -> Sequence[Reward]:
        rows = await self.session.scalars(
            select(Reward)
            .where(Reward.venue_id == venue_id)
            .order_by(Reward.sent_at.desc(), Reward.id.desc())
        )
        return rows.all()

    async def reward_of(
        self, venue_id: uuid.UUID, reward_code: str, *, for_update: bool = False
    ) -> Reward | None:
        """One of this venue's rewards. Another venue's code finds nothing."""
        query = select(Reward).where(Reward.venue_id == venue_id, Reward.reward_code == reward_code)
        if for_update:
            query = query.with_for_update()
        return (await self.session.execute(query)).scalar_one_or_none()

    async def reward_with_venue(
        self, reward_code: str, *, for_update: bool = False
    ) -> tuple[Reward, Venue] | None:
        query = (
            select(Reward, Venue)
            .join(Venue, Venue.id == Reward.venue_id)
            .where(Reward.reward_code == reward_code)
        )
        if for_update:
            query = query.with_for_update(of=Reward)
        row = (await self.session.execute(query)).one_or_none()
        return (row[0], row[1]) if row else None

    async def pending_count(self, venue_id: uuid.UUID) -> int:
        count = await self.session.scalar(
            select(func.count())
            .select_from(Reward)
            .where(Reward.venue_id == venue_id, Reward.status == RewardStatus.PENDING)
        )
        return count or 0

    async def for_review(
        self, status: RewardStatus, *, offset: int, limit: int
    ) -> tuple[Sequence[Row[Any]], int]:
        """Rewards with their venue. Pending ones oldest first (first come, first reviewed);
        the rest most recently reviewed first."""
        where = (Reward.status == status, Venue.deleted_at.is_(None))
        order = (
            (Reward.sent_at, Reward.id)
            if status == RewardStatus.PENDING
            else (Reward.reviewed_at.desc().nulls_last(), Reward.id)
        )
        total = await self.session.scalar(
            select(func.count())
            .select_from(Reward)
            .join(Venue, Venue.id == Reward.venue_id)
            .where(*where)
        )
        rows = await self.session.execute(
            select(Reward, Venue.venue_code, Venue.name, Venue.rewards_enabled)
            .join(Venue, Venue.id == Reward.venue_id)
            .where(*where)
            .order_by(*order)
            .offset(offset)
            .limit(limit)
        )
        return rows.all(), total or 0

    # --- visits -------------------------------------------------------------------------

    async def counted_visits_since(self, venue_id: uuid.UUID, first_day: date) -> int:
        count = await self.session.scalar(
            select(func.count())
            .select_from(Visit)
            .where(
                Visit.venue_id == venue_id,
                Visit.status == VisitStatus.VALID,
                Visit.visit_date >= first_day,
            )
        )
        return count or 0

    async def counted_visits_per_customer(self, venue_id: uuid.UUID) -> dict[uuid.UUID, int]:
        """How many counted Notchs each customer has here. Removed Notchs don't count. For
        totals only: never sent to the venue per customer."""
        rows = await self.session.execute(
            select(Visit.user_id, func.count())
            .where(Visit.venue_id == venue_id, Visit.status == VisitStatus.VALID)
            .group_by(Visit.user_id)
        )
        return {user_id: count for user_id, count in rows.all()}
