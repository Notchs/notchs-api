"""The audit log page for admins: newest first, filtered by who, what, which record and when.

References come in as people see them, and are looked up here:

    ADM-XXXXXXXX   an admin
    VEN-XXXXXXXX   a venue: its owner logins and counter phone as "who"; the venue, its Notchs
                   and its logins as "what"
    APP-, CLM-...  any other record, by its public code ("what" only)
    @handle        a customer (the @ is optional)

An unknown reference finds nothing (no error), the same as a search.
"""

import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.common.dependencies import PaginationParams
from app.common.schemas import PaginatedResponse
from app.modules.audit.exceptions import AuditRangeInvalidException
from app.modules.audit.models import ActorType, AuditLog
from app.modules.audit.repository import AuditFilter, AuditRepository
from app.modules.audit.schemas import AuditActorOut, AuditLogOut

DEFAULT_RANGE = timedelta(days=30)
MAX_RANGE = timedelta(days=366)

CODE = re.compile(r"^[A-Z]{3}-[0-9A-Z]{8}$")

# Accounts are stored by id; the page shows them by code or handle.
ACCOUNT_TABLES = ("users", "venue_members", "admin_users")


class AuditLogService:
    def __init__(self, session: AsyncSession) -> None:
        self.repository = AuditRepository(session)

    async def list(
        self,
        pagination: PaginationParams,
        *,
        actor_type: ActorType | None = None,
        actor: str | None = None,
        about: str | None = None,
        action: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        now: datetime | None = None,
    ) -> PaginatedResponse[AuditLogOut]:
        until = until or now or datetime.now(UTC)
        since = since or until - DEFAULT_RANGE
        if since >= until or until - since > MAX_RANGE:
            raise AuditRangeInvalidException()

        codes, accounts = await self._about(about) if about else ((), ())
        where = AuditFilter(
            since=since,
            until=until,
            actor_type=actor_type,
            actor_ids=await self._actor(actor) if actor else None,
            action=action,
            entity_codes=codes,
            entity_accounts=accounts,
            entity_given=about is not None,
        )
        rows, total = await self.repository.page(where, pagination.offset, pagination.size)
        items = await self._out(rows)
        return PaginatedResponse.build(items, total, pagination.page, pagination.size)

    async def _actor(self, ref: str) -> tuple[tuple[ActorType, ...], tuple[uuid.UUID, ...]]:
        """Who: the actor types and ids a reference stands for."""
        code = ref.upper()
        if CODE.fullmatch(code):
            if code.startswith("ADM-"):
                admin = await self.repository.admin_by_code(code)
                return (ActorType.ADMIN,), (admin.id,) if admin else ()
            if code.startswith("VEN-"):
                members, devices = await self.repository.venue_logins(code)
                return (ActorType.VENUE_MEMBER, ActorType.DEVICE), (*members, *devices)
            return (), ()
        user_id = await self.repository.user_id_by_handle(ref.lstrip("@").lower())
        return (ActorType.USER,), (user_id,) if user_id else ()

    async def _about(self, ref: str) -> tuple[tuple[str, ...], tuple[tuple[str, uuid.UUID], ...]]:
        """What: public codes, and accounts (table, id), a reference stands for."""
        code = ref.upper()
        if CODE.fullmatch(code):
            if code.startswith("ADM-"):
                admin = await self.repository.admin_by_code(code)
                return (), (("admin_users", admin.id),) if admin else ()
            if code.startswith("VEN-"):
                members, _ = await self.repository.venue_logins(code)
                return (code,), tuple(("venue_members", member) for member in members)
            return (code,), ()
        user_id = await self.repository.user_id_by_handle(ref.lstrip("@").lower())
        return (), (("users", user_id),) if user_id else ()

    async def _out(self, rows: list[AuditLog] | tuple[AuditLog, ...]) -> list[AuditLogOut]:
        ids: dict[str, set[uuid.UUID]] = {
            "admin": set(),
            "user": set(),
            "member": set(),
            "device": set(),
        }
        for row in rows:
            if row.actor_id is not None:
                kind = _ACTOR_KIND.get(ActorType(row.actor_type))
                if kind:
                    ids[kind].add(row.actor_id)
            account = _account_id(row)
            if account is not None:
                ids[_TABLE_KIND[row.entity_type]].add(account)

        admins = await self.repository.admins(ids["admin"]) if ids["admin"] else {}
        handles = await self.repository.handles(ids["user"]) if ids["user"] else {}
        members = await self.repository.member_venues(ids["member"]) if ids["member"] else {}
        devices = await self.repository.device_venues(ids["device"]) if ids["device"] else {}

        def who(row: AuditLog) -> AuditActorOut:
            kind = ActorType(row.actor_type)
            found: tuple[str, str | None] | None = None
            if row.actor_id is not None:
                if kind == ActorType.ADMIN:
                    found = admins.get(row.actor_id)
                elif kind == ActorType.USER:
                    handle = handles.get(row.actor_id)
                    found = (f"@{handle}", None) if handle else None
                elif kind == ActorType.VENUE_MEMBER:
                    found = members.get(row.actor_id)
                elif kind == ActorType.DEVICE:
                    found = devices.get(row.actor_id)
            ref, name = found if found else (None, None)
            return AuditActorOut(type=kind, ref=ref, name=name)

        def what(row: AuditLog) -> str | None:
            account = _account_id(row)
            if account is None:
                return None if row.entity_type in ACCOUNT_TABLES else row.entity_id
            if row.entity_type == "admin_users":
                return admins[account][0] if account in admins else None
            if row.entity_type == "users":
                return f"@{handles[account]}" if account in handles else None
            return members[account][0] if account in members else None

        return [
            AuditLogOut(
                at=row.created_at,
                action=row.action,
                actor=who(row),
                entity_type=row.entity_type,
                entity_ref=what(row),
                before=row.before,
                after=row.after,
                ip_address=str(row.ip_address) if row.ip_address is not None else None,
                request_id=row.request_id,
            )
            for row in rows
        ]


_ACTOR_KIND = {
    ActorType.ADMIN: "admin",
    ActorType.USER: "user",
    ActorType.VENUE_MEMBER: "member",
    ActorType.DEVICE: "device",
}
_TABLE_KIND = {"admin_users": "admin", "users": "user", "venue_members": "member"}


def _account_id(row: AuditLog) -> uuid.UUID | None:
    """The account an entry is about, if it is about an account."""
    if row.entity_type not in ACCOUNT_TABLES or row.entity_id is None:
        return None
    try:
        return uuid.UUID(row.entity_id)
    except ValueError:
        return None
