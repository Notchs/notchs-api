"""The audit log writer: `record()` adds one row to `audit_logs` in the caller's transaction, so
the entry is saved exactly when the change is.

Routers build an `Actor` (who, and the request's IP and id); services call `record()` after the
change. `before` and `after` hold the changed fields only. Never pass phone numbers, emails,
passwords, tokens or secrets: `clean()` drops such keys anyway, as a safety net.

What an entry points at (`entity_type`, `entity_id`): the table, and the record's public code
(VEN-, APP-, CLM-, RWD-...). Accounts (`users`, `venue_members`, `admin_users`) by their id,
since a handle or an email can change; the admin page shows their handle or code instead.
A venue's Notch is `visits`, `<venue code>/<notch number>`.

When the change fails, its entry goes too. Security events that end in an error (a failed
login) are committed by their service before it raises, so they stay.
"""

import dataclasses
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.http import client_ip
from app.core.logging import get_logger
from app.modules.audit.models import ActorType, AuditLog

logger = get_logger(__name__)

MAX_REQUEST_ID_LENGTH = 32

# Keys that may hold personal data or secrets: never stored, at any depth. "code" alone is an
# emailed or WhatsApp code; public codes have a prefix (`venue_code`, `reward`), so they stay.
FORBIDDEN_KEY_PARTS = ("phone", "email", "password", "token", "otp", "secret", "cookie", "hash")
FORBIDDEN_KEYS = frozenset({"code"})


@dataclass(frozen=True, slots=True)
class Actor:
    type: ActorType
    id: uuid.UUID | None
    ip: str | None = None
    request_id: str | None = None

    def acting_as(self, actor_type: ActorType, actor_id: uuid.UUID | None) -> Actor:
        """The same request, once we know who it is (e.g. after a login)."""
        return dataclasses.replace(self, type=actor_type, id=actor_id)


def actor(request: Request, actor_type: ActorType, actor_id: uuid.UUID | None) -> Actor:
    request_id = getattr(request.state, "request_id", None)
    return Actor(
        type=actor_type,
        id=actor_id,
        ip=client_ip(request),
        request_id=request_id[:MAX_REQUEST_ID_LENGTH] if request_id else None,
    )


def visitor(request: Request) -> Actor:
    """Someone not logged in (yet): a login attempt, a public form."""
    return actor(request, ActorType.PUBLIC, None)


def is_forbidden_key(key: str) -> bool:
    lowered = key.lower()
    return lowered in FORBIDDEN_KEYS or any(part in lowered for part in FORBIDDEN_KEY_PARTS)


def clean(values: dict[str, Any] | None) -> dict[str, Any] | None:
    """`values` ready for the log: personal or secret keys dropped (a warning names the key,
    never its value), dates, decimals, ids and enums as plain JSON."""
    if values is None:
        return None
    return {key: _plain(value) for key, value in values.items() if _allowed(key)}


def _allowed(key: str) -> bool:
    if is_forbidden_key(key):
        logger.warning("Audit: dropped the key %r, it may hold personal data", key)
        return False
    return True


def _plain(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items() if _allowed(str(k))}
    if isinstance(value, list | tuple | set | frozenset):
        return [_plain(item) for item in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal | uuid.UUID):
        return str(value)
    return value


async def record(
    session: AsyncSession,
    who: Actor,
    action: str,
    entity_type: str,
    entity_id: str | None,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            actor_type=who.type,
            actor_id=who.id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before=clean(before),
            after=clean(after),
            ip_address=who.ip,
            request_id=who.request_id,
        )
    )
    await session.flush()


async def record_and_keep(
    session: AsyncSession,
    who: Actor,
    action: str,
    entity_type: str,
    entity_id: str | None,
    *,
    after: dict[str, Any] | None = None,
) -> None:
    """For a security event whose request then fails (a wrong password): committed now, so the
    error's rollback doesn't take it away. Only call it when nothing else is waiting to be
    saved in the session."""
    await record(session, who, action, entity_type, entity_id, after=after)
    await session.commit()
