"""Shared set-up for the audit database tests."""

import json
import uuid

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog

# The address the test client calls from (tests/integration/conftest.py).
CLIENT_IP = "203.0.113.7"


async def entries(
    db: AsyncSession, action: str | None = None, *, entity_id: str | None = None
) -> list[AuditLog]:
    query = select(AuditLog).order_by(AuditLog.id).execution_options(populate_existing=True)
    if action is not None:
        query = query.where(AuditLog.action == action)
    if entity_id is not None:
        query = query.where(AuditLog.entity_id == entity_id)
    return list(await db.scalars(query))


async def admin_id(api: AsyncClient, cookies: dict[str, str]) -> uuid.UUID:
    return uuid.UUID((await api.get("/admin/me", cookies=cookies)).json()["data"]["id"])


def dump(rows: list[AuditLog]) -> str:
    """Everything the entries hold, as text, to look for what must never be there."""
    return json.dumps(
        [[row.action, row.entity_id, row.before, row.after] for row in rows], default=str
    )
