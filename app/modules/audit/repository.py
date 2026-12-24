"""Reads for the audit log page. Every filter is a bound parameter, never pasted into SQL.

The table is split by month on `created_at`, so every query has a time range: Postgres then
only reads the months in it.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminUser
from app.modules.audit.models import ActorType, AuditLog
from app.modules.users.models import User
from app.modules.venues.models import CounterDevice, Venue, VenueMember


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True, slots=True)
class AuditFilter:
    since: datetime
    until: datetime
    actor_type: ActorType | None = None
    # Who: (actor type, ids). None means anyone.
    actor_ids: tuple[tuple[ActorType, ...], tuple[uuid.UUID, ...]] | None = None
    # An exact action (`claim.approved`), or a group ending in a dot (`auth.`).
    action: str | None = None
    # What: public codes (a Notch `VEN-.../12` matches its venue's code too), and accounts.
    entity_codes: tuple[str, ...] = ()
    entity_accounts: tuple[tuple[str, uuid.UUID], ...] = field(default_factory=tuple)
    entity_given: bool = False


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def page(
        self, where: AuditFilter, offset: int, limit: int
    ) -> tuple[Sequence[AuditLog], int]:
        conditions = self._conditions(where)
        total = await self.session.scalar(
            select(func.count()).select_from(AuditLog).where(*conditions)
        )
        rows = await self.session.scalars(
            select(AuditLog)
            .where(*conditions)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return rows.all(), total or 0

    @staticmethod
    def _conditions(where: AuditFilter) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = [
            AuditLog.created_at >= where.since,
            AuditLog.created_at < where.until,
        ]
        if where.actor_type is not None:
            conditions.append(AuditLog.actor_type == where.actor_type)
        if where.actor_ids is not None:
            types, ids = where.actor_ids
            conditions.append(and_(AuditLog.actor_type.in_(types), AuditLog.actor_id.in_(ids)))
        if where.action is not None:
            if where.action.endswith("."):
                pattern = f"{_escape_like(where.action)}%"
                conditions.append(AuditLog.action.like(pattern, escape="\\"))
            else:
                conditions.append(AuditLog.action == where.action)
        if where.entity_given:
            matches: list[ColumnElement[bool]] = []
            for code in where.entity_codes:
                matches.append(AuditLog.entity_id == code)
                matches.append(AuditLog.entity_id.like(f"{_escape_like(code)}/%", escape="\\"))
            for table, account_id in where.entity_accounts:
                matches.append(
                    and_(AuditLog.entity_type == table, AuditLog.entity_id == str(account_id))
                )
            # Nothing found for the given reference: nothing matches.
            conditions.append(or_(*matches) if matches else AuditLog.id.is_(None))
        return conditions

    # --- looking people up ----------------------------------------------------------------

    async def admin_by_code(self, code: str) -> AdminUser | None:
        return await self.session.scalar(select(AdminUser).where(AdminUser.admin_user_code == code))

    async def user_id_by_handle(self, handle: str) -> uuid.UUID | None:
        return await self.session.scalar(select(User.id).where(User.handle == handle))

    async def venue_logins(self, venue_code: str) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
        """A venue's owner logins and counter phones, for "what did this venue do"."""
        venue_id = await self.session.scalar(select(Venue.id).where(Venue.venue_code == venue_code))
        if venue_id is None:
            return [], []
        members = await self.session.scalars(
            select(VenueMember.id).where(VenueMember.venue_id == venue_id)
        )
        devices = await self.session.scalars(
            select(CounterDevice.id).where(CounterDevice.venue_id == venue_id)
        )
        return list(members), list(devices)

    async def admins(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str]]:
        """id -> (ADM- code, name)."""
        rows = await self.session.execute(
            select(AdminUser.id, AdminUser.admin_user_code, AdminUser.name).where(
                AdminUser.id.in_(list(ids))
            )
        )
        return {row.id: (row.admin_user_code, row.name) for row in rows}

    async def handles(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
        rows = await self.session.execute(
            select(User.id, User.handle).where(User.id.in_(list(ids)))
        )
        return {row.id: row.handle for row in rows}

    async def member_venues(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str]]:
        """Venue login id -> (VEN- code, venue name)."""
        rows = await self.session.execute(
            select(VenueMember.id, Venue.venue_code, Venue.name)
            .join(Venue, Venue.id == VenueMember.venue_id)
            .where(VenueMember.id.in_(list(ids)))
        )
        return {row.id: (row.venue_code, row.name) for row in rows}

    async def device_venues(self, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str]]:
        """Counter phone id -> (VEN- code, venue name)."""
        rows = await self.session.execute(
            select(CounterDevice.id, Venue.venue_code, Venue.name)
            .join(Venue, Venue.id == CounterDevice.venue_id)
            .where(CounterDevice.id.in_(list(ids)))
        )
        return {row.id: (row.venue_code, row.name) for row in rows}
