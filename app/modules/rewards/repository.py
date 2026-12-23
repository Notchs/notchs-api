"""Data access for rewards. Visits are read only as counts per customer, never who they are."""

import uuid
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

from sqlalchemy import Row, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.locations.models import Area
from app.modules.rewards.models import Redemption, RedemptionStatus, Reward, RewardStatus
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

    async def counted_visits_of(
        self, user_id: uuid.UUID, venue_id: uuid.UUID
    ) -> tuple[int, date | None]:
        """A customer's counted Notchs here and the day of their first."""
        row = (
            await self.session.execute(
                select(func.count(), func.min(Visit.visit_date)).where(
                    Visit.user_id == user_id,
                    Visit.venue_id == venue_id,
                    Visit.status == VisitStatus.VALID,
                )
            )
        ).one()
        return row[0], row[1]

    async def notched_on(self, user_id: uuid.UUID, venue_id: uuid.UUID, day: date) -> bool:
        found = await self.session.scalar(
            select(Visit.id).where(
                Visit.user_id == user_id,
                Visit.venue_id == venue_id,
                Visit.visit_date == day,
                Visit.status == VisitStatus.VALID,
            )
        )
        return found is not None

    # --- redemptions --------------------------------------------------------------------

    @staticmethod
    def _holds_points(now: datetime):
        """Given, or still waiting: the points that are spent or locked."""
        return or_(
            Redemption.status == RedemptionStatus.GIVEN,
            and_(Redemption.status == RedemptionStatus.WAITING, Redemption.expires_at > now),
        )

    async def used_points_per_customer(
        self, venue_id: uuid.UUID, now: datetime
    ) -> dict[uuid.UUID, int]:
        rows = await self.session.execute(
            select(Redemption.user_id, func.sum(Redemption.points))
            .where(Redemption.venue_id == venue_id, self._holds_points(now))
            .group_by(Redemption.user_id)
        )
        return {user_id: int(points) for user_id, points in rows.all()}

    async def used_points_of(self, user_id: uuid.UUID, venue_id: uuid.UUID, now: datetime) -> int:
        points = await self.session.scalar(
            select(func.coalesce(func.sum(Redemption.points), 0)).where(
                Redemption.user_id == user_id,
                Redemption.venue_id == venue_id,
                self._holds_points(now),
            )
        )
        return int(points or 0)

    async def claimed_since(self, reward_id: uuid.UUID, since: datetime, now: datetime) -> int:
        """Claims of a reward since `since` that count towards its daily limit: given, or
        still waiting. Rejected and expired ones don't use it up."""
        count = await self.session.scalar(
            select(func.count())
            .select_from(Redemption)
            .where(
                Redemption.reward_id == reward_id,
                Redemption.created_at >= since,
                self._holds_points(now),
            )
        )
        return count or 0

    async def expire_stale(self, venue_id: uuid.UUID, now: datetime) -> None:
        """Waiting codes past their time become `expired` (their points are already back)."""
        await self.session.execute(
            update(Redemption)
            .where(
                Redemption.venue_id == venue_id,
                Redemption.status == RedemptionStatus.WAITING,
                Redemption.expires_at <= now,
            )
            .values(status=RedemptionStatus.EXPIRED, closed_at=Redemption.expires_at)
            .execution_options(synchronize_session=False)
        )

    async def cancel_waiting(
        self, user_id: uuid.UUID, now: datetime, venue_id: uuid.UUID | None = None
    ) -> int:
        """Cancel a customer's waiting codes (at one place, or everywhere). Their points come
        back. Returns how many were cancelled."""
        query = (
            update(Redemption)
            .where(Redemption.user_id == user_id, Redemption.status == RedemptionStatus.WAITING)
            .values(status=RedemptionStatus.CANCELLED, closed_at=now)
            .execution_options(synchronize_session=False)
        )
        if venue_id is not None:
            query = query.where(Redemption.venue_id == venue_id)
        result = await self.session.execute(query)
        return result.rowcount or 0

    async def waiting_of(
        self, user_id: uuid.UUID, venue_id: uuid.UUID, now: datetime
    ) -> Redemption | None:
        return await self.session.scalar(
            select(Redemption).where(
                Redemption.user_id == user_id,
                Redemption.venue_id == venue_id,
                Redemption.status == RedemptionStatus.WAITING,
                Redemption.expires_at > now,
            )
        )

    async def waiting_at(self, venue_id: uuid.UUID, now: datetime) -> Sequence[Row[Any]]:
        """The place's codes still working, with their reward's code and name."""
        rows = await self.session.execute(
            select(Redemption, Reward.reward_code, Reward.name)
            .join(Reward, Reward.id == Redemption.reward_id)
            .where(
                Redemption.venue_id == venue_id,
                Redemption.status == RedemptionStatus.WAITING,
                Redemption.expires_at > now,
            )
        )
        return rows.all()

    async def expired_at(self, venue_id: uuid.UUID, since: datetime) -> Sequence[Row[Any]]:
        """The place's codes that ran out since `since`, newest first, with their reward's code
        and name."""
        rows = await self.session.execute(
            select(Redemption, Reward.reward_code, Reward.name)
            .join(Reward, Reward.id == Redemption.reward_id)
            .where(
                Redemption.venue_id == venue_id,
                Redemption.status == RedemptionStatus.EXPIRED,
                Redemption.expires_at >= since,
            )
            .order_by(Redemption.expires_at.desc())
        )
        return rows.all()

    async def claimed_at_venue_since(
        self, venue_id: uuid.UUID, since: datetime
    ) -> Sequence[Row[Any]]:
        """The place's claims since `since`, newest first, with their reward's code and name."""
        rows = await self.session.execute(
            select(Redemption, Reward.reward_code, Reward.name)
            .join(Reward, Reward.id == Redemption.reward_id)
            .where(Redemption.venue_id == venue_id, Redemption.created_at >= since)
            .order_by(Redemption.created_at.desc(), Redemption.id.desc())
        )
        return rows.all()

    async def redemption_of_venue(
        self, venue_id: uuid.UUID, redemption_code: str
    ) -> Row[Any] | None:
        """One of the place's claims, locked, with its reward's code and name. Another place's
        code finds nothing."""
        row = (
            await self.session.execute(
                select(Redemption, Reward.reward_code, Reward.name)
                .join(Reward, Reward.id == Redemption.reward_id)
                .where(
                    Redemption.venue_id == venue_id,
                    Redemption.redemption_code == redemption_code,
                )
                .with_for_update(of=Redemption)
            )
        ).one_or_none()
        return row

    async def redemption_of_user(self, user_id: uuid.UUID, redemption_code: str) -> Row[Any] | None:
        """One of the customer's own claims, with the reward and the place."""
        return (
            await self.session.execute(
                select(Redemption, Reward, Venue)
                .join(Reward, Reward.id == Redemption.reward_id)
                .join(Venue, Venue.id == Redemption.venue_id)
                .where(
                    Redemption.user_id == user_id,
                    Redemption.redemption_code == redemption_code,
                )
            )
        ).one_or_none()

    async def given_since(
        self, venue_id: uuid.UUID, since: datetime
    ) -> dict[uuid.UUID, tuple[int, int]]:
        """Rewards given at the place since `since`: per reward, how many and their points."""
        rows = await self.session.execute(
            select(Redemption.reward_id, func.count(), func.sum(Redemption.points))
            .where(
                Redemption.venue_id == venue_id,
                Redemption.status == RedemptionStatus.GIVEN,
                Redemption.closed_at >= since,
            )
            .group_by(Redemption.reward_id)
        )
        return {reward_id: (count, int(points)) for reward_id, count, points in rows.all()}

    async def waiting_count(self, venue_id: uuid.UUID, now: datetime) -> int:
        count = await self.session.scalar(
            select(func.count())
            .select_from(Redemption)
            .where(
                Redemption.venue_id == venue_id,
                Redemption.status == RedemptionStatus.WAITING,
                Redemption.expires_at > now,
            )
        )
        return count or 0

    # --- one customer's places ----------------------------------------------------------

    async def counted_visits_by_venue(self, user_id: uuid.UUID) -> dict[uuid.UUID, int]:
        rows = await self.session.execute(
            select(Visit.venue_id, func.count())
            .where(Visit.user_id == user_id, Visit.status == VisitStatus.VALID)
            .group_by(Visit.venue_id)
        )
        return {venue_id: count for venue_id, count in rows.all()}

    async def used_points_by_venue(self, user_id: uuid.UUID, now: datetime) -> dict[uuid.UUID, int]:
        rows = await self.session.execute(
            select(Redemption.venue_id, func.sum(Redemption.points))
            .where(Redemption.user_id == user_id, self._holds_points(now))
            .group_by(Redemption.venue_id)
        )
        return {venue_id: int(points) for venue_id, points in rows.all()}

    async def notched_venues_on(self, user_id: uuid.UUID, day: date) -> set[uuid.UUID]:
        rows = await self.session.scalars(
            select(Visit.venue_id).where(
                Visit.user_id == user_id,
                Visit.visit_date == day,
                Visit.status == VisitStatus.VALID,
            )
        )
        return set(rows)

    async def venues_with_area(self, venue_ids: list[uuid.UUID]) -> Sequence[Row[Any]]:
        """The places (not deleted), with their area's name."""
        rows = await self.session.execute(
            select(Venue, Area.name)
            .outerjoin(Area, Area.id == Venue.area_id)
            .where(Venue.id.in_(venue_ids), Venue.deleted_at.is_(None))
        )
        return rows.all()

    async def live_rewards_of(self, venue_ids: list[uuid.UUID]) -> Sequence[Reward]:
        """Approved rewards at these places, on or paused, cheapest first."""
        rows = await self.session.scalars(
            select(Reward)
            .where(Reward.venue_id.in_(venue_ids), Reward.status == RewardStatus.LIVE)
            .order_by(Reward.points_needed, Reward.name)
        )
        return rows.all()

    async def waiting_codes_of(self, user_id: uuid.UUID, now: datetime) -> Sequence[Row[Any]]:
        rows = await self.session.execute(
            select(Redemption, Reward, Venue)
            .join(Reward, Reward.id == Redemption.reward_id)
            .join(Venue, Venue.id == Redemption.venue_id)
            .where(
                Redemption.user_id == user_id,
                Redemption.status == RedemptionStatus.WAITING,
                Redemption.expires_at > now,
            )
        )
        return rows.all()

    async def history_of(
        self, user_id: uuid.UUID, now: datetime, *, offset: int, limit: int
    ) -> tuple[Sequence[Row[Any]], int]:
        """The customer's finished claims (given, rejected, expired, cancelled), newest first. A
        waiting code past its time is finished too."""
        finished = and_(
            Redemption.user_id == user_id,
            or_(Redemption.status != RedemptionStatus.WAITING, Redemption.expires_at <= now),
        )
        ended = func.coalesce(Redemption.closed_at, Redemption.expires_at)
        total = await self.session.scalar(
            select(func.count()).select_from(Redemption).where(finished)
        )
        rows = await self.session.execute(
            select(Redemption, Reward, Venue)
            .join(Reward, Reward.id == Redemption.reward_id)
            .join(Venue, Venue.id == Redemption.venue_id)
            .where(finished)
            .order_by(ended.desc(), Redemption.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return rows.all(), total or 0
