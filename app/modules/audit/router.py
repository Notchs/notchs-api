"""`/admin/audit-logs`: who did what, and when. Admins only (role `admin`), not reviewers."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.common.dependencies import DBSession, Pagination
from app.common.schemas import CustomResponse, PaginatedResponse
from app.modules.admin_users.permissions import Action, Module
from app.modules.audit.listing import AuditLogService
from app.modules.audit.models import ActorType
from app.modules.audit.schemas import AuditLogOut
from app.modules.auth.dependencies import CurrentAdmin, allow

router = APIRouter(prefix="/admin/audit-logs", tags=["Admin: audit log"])

# A public code (ADM-, VEN-, APP-, CLM-, RWD-...) or a customer's handle, with or without @.
REFERENCE = r"^([A-Za-z]{3}-[0-9A-Za-z]{8}|@?[a-z0-9._]{3,30})$"


def get_audit_log_service(session: DBSession) -> AuditLogService:
    return AuditLogService(session)


AuditLogServiceDep = Annotated[AuditLogService, Depends(get_audit_log_service)]


@router.get(
    "",
    dependencies=[allow(Module.AUDIT_LOG, Action.VIEW)],
    response_model=CustomResponse[PaginatedResponse[AuditLogOut]],
    summary="Who did what, newest first: the last 30 days unless a range is given (max a year)",
)
async def audit_logs(
    _: CurrentAdmin,
    service: AuditLogServiceDep,
    pagination: Pagination,
    actor_type: ActorType | None = None,
    actor: Annotated[
        str | None,
        Query(
            max_length=31,
            pattern=REFERENCE,
            description="Who: an ADM- or VEN- code, or a customer's @handle",
        ),
    ] = None,
    about: Annotated[
        str | None,
        Query(
            max_length=31,
            pattern=REFERENCE,
            description="What: a record's public code, or a customer's @handle",
        ),
    ] = None,
    action: Annotated[
        str | None,
        Query(
            max_length=40,
            pattern=r"^[a-z_]+(\.[a-z_]*)?$",
            description="An action, e.g. claim.approved, or a group ending in a dot, e.g. auth.",
        ),
    ] = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> CustomResponse[PaginatedResponse[AuditLogOut]]:
    data = await service.list(
        pagination,
        actor_type=actor_type,
        actor=actor,
        about=about,
        action=action,
        since=since,
        until=until,
    )
    return CustomResponse(message="OK", data=data)
