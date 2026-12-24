"""The audit log page (`GET /admin/audit-logs`). People are shown by their public code, handle
or venue, never by an internal id, and never by a phone number or email."""

from datetime import datetime
from typing import Any

from app.common.schemas import BaseSchema
from app.modules.audit.models import ActorType


class AuditActorOut(BaseSchema):
    type: ActorType
    # ADM- code for an admin, VEN- code for a venue's owner or counter phone, @handle for a
    # customer. None for the system, a visitor, or an account that no longer exists.
    ref: str | None = None
    # An admin's name, or the venue's name. None for customers (their handle is enough).
    name: str | None = None


class AuditLogOut(BaseSchema):
    at: datetime
    action: str
    actor: AuditActorOut
    entity_type: str
    # The record's public code (or @handle, or VEN- code for a venue's login). None when there
    # is no record, e.g. a failed login with an unknown email.
    entity_ref: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    ip_address: str | None
    request_id: str | None
