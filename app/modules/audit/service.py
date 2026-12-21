"""The audit log writer: `record()` adds one row to `audit_logs` in the caller's transaction, so
the entry is saved exactly when the change is.

Routers build an `Actor` (who, and the request's IP and id); services call `record()` after the
change. `before` and `after` hold the changed fields only. Never pass phone numbers, emails,
passwords, tokens or secrets.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.http import client_ip
from app.modules.audit.models import ActorType, AuditLog

MAX_REQUEST_ID_LENGTH = 32


@dataclass(frozen=True, slots=True)
class Actor:
    type: ActorType
    id: uuid.UUID | None
    ip: str | None = None
    request_id: str | None = None


def actor(request: Request, actor_type: ActorType, actor_id: uuid.UUID | None) -> Actor:
    request_id = getattr(request.state, "request_id", None)
    return Actor(
        type=actor_type,
        id=actor_id,
        ip=client_ip(request),
        request_id=request_id[:MAX_REQUEST_ID_LENGTH] if request_id else None,
    )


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
            before=before,
            after=after,
            ip_address=who.ip,
            request_id=who.request_id,
        )
    )
    await session.flush()
