"""Shared set-up for the rewards database tests."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog
from app.modules.rewards.models import Reward, RewardStatus
from app.modules.users.models import User
from app.modules.venues.models import Venue, VenueStatus
from tests.integration.test_leaderboards import ledger_visit
from tests.integration.test_scan_bot import add_customer


def ago(**delta: float) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


async def switch_on(db: AsyncSession, venue_id: uuid.UUID, on: bool = True) -> Venue:
    venue = await db.get(Venue, venue_id)
    venue.rewards_enabled = on
    await db.commit()
    return venue


async def add_reward(
    db: AsyncSession,
    venue_id: uuid.UUID,
    status: RewardStatus = RewardStatus.LIVE,
    *,
    points: int = 50,
    is_on: bool = False,
    sent_at: datetime | None = None,
    name: str = "Free Cold Coffee",
) -> Reward:
    reward = Reward(
        venue_id=venue_id,
        name=name,
        points_needed=points,
        status=status,
        is_on=is_on,
        sent_at=sent_at or datetime.now(UTC),
        review_note="Needs to be a menu item." if status == RewardStatus.REJECTED else None,
    )
    db.add(reward)
    await db.commit()
    return reward


async def visits(db: AsyncSession, user: User, venue: Venue, count: int, *, start_days: int = 1):
    """`count` counted Notchs on different days, the newest `start_days` ago."""
    rows = []
    for n in range(count):
        row = await ledger_visit(db, user, venue, 10, at=ago(days=start_days + n))
        row.visit_no_at_venue = count - n
        rows.append(row)
    await db.commit()
    return rows


async def audit_rows(db: AsyncSession, entity_id: str) -> list[AuditLog]:
    rows = await db.scalars(
        select(AuditLog).where(AuditLog.entity_id == entity_id).order_by(AuditLog.id)
    )
    return list(rows)


async def live_place(db: AsyncSession, venue_id: uuid.UUID) -> Venue:
    """A live place with rewards switched on."""
    venue = await db.get(Venue, venue_id)
    venue.status = VenueStatus.COUNTER_LIVE
    venue.rewards_enabled = True
    await db.commit()
    return venue


async def regular(db: AsyncSession, venue: Venue, count: int, *, today: bool = True) -> User:
    """A customer with `count` counted Notchs at the place, the newest today (or yesterday)."""
    user = await add_customer(db)
    for n in range(count):
        days = n if today else n + 1
        at = ago(seconds=30) if days == 0 else ago(days=days)
        row = await ledger_visit(db, user, venue, 10, at=at)
        row.visit_no_at_venue = count - n
    await db.commit()
    return user
