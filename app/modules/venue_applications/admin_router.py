"""`/admin/venue-applications`: the review queue. Admins and reviewers can view; only admins
(role `admin`) can approve or reject."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request

from app.common.dependencies import DBSession, Pagination, RedisClient
from app.common.schemas import CustomResponse, PaginatedResponse
from app.jobs.email import EmailQueue, get_email_queue
from app.modules.admin_users.permissions import Action, Module
from app.modules.audit.models import ActorType
from app.modules.audit.service import actor
from app.modules.auth.dependencies import CurrentAdmin, allow
from app.modules.venue_applications.admin_service import ApplicationReviewService
from app.modules.venue_applications.models import ApplicationStatus
from app.modules.venue_applications.schemas import (
    ApplicationOut,
    ApprovedOut,
    ApproveIn,
    RejectIn,
)

router = APIRouter(prefix="/admin/venue-applications", tags=["Admin: venue applications"])


def get_review_service(session: DBSession, redis: RedisClient) -> ApplicationReviewService:
    return ApplicationReviewService(session, redis)


ReviewServiceDep = Annotated[ApplicationReviewService, Depends(get_review_service)]
EmailQueueDep = Annotated[EmailQueue, Depends(get_email_queue)]


@router.get(
    "",
    dependencies=[allow(Module.VENUE_APPLICATIONS, Action.VIEW)],
    response_model=CustomResponse[PaginatedResponse[ApplicationOut]],
    summary="The review queue, oldest first. Defaults to pending applications",
)
async def list_applications(
    _: CurrentAdmin,
    service: ReviewServiceDep,
    pagination: Pagination,
    status: ApplicationStatus | None = ApplicationStatus.PENDING,
) -> CustomResponse[PaginatedResponse[ApplicationOut]]:
    items, total = await service.list(pagination, status=status)
    page = PaginatedResponse.build(
        [ApplicationOut.model_validate(item) for item in items],
        total,
        pagination.page,
        pagination.size,
    )
    return CustomResponse(message="OK", data=page)


@router.get(
    "/{ref}",
    dependencies=[allow(Module.VENUE_APPLICATIONS, Action.VIEW)],
    response_model=CustomResponse[ApplicationOut],
    summary="One application, by id or APP- code",
)
async def get_application(
    ref: str, _: CurrentAdmin, service: ReviewServiceDep
) -> CustomResponse[ApplicationOut]:
    return CustomResponse(message="OK", data=ApplicationOut.model_validate(await service.get(ref)))


@router.post(
    "/{ref}/approve",
    dependencies=[allow(Module.VENUE_APPLICATIONS, Action.EDIT)],
    response_model=CustomResponse[ApprovedOut],
    summary="Create the venue and its owner login, then email the set-password link",
)
async def approve(
    ref: str,
    body: ApproveIn,
    request: Request,
    admin: CurrentAdmin,
    service: ReviewServiceDep,
    background: BackgroundTasks,
    emails: EmailQueueDep,
) -> CustomResponse[ApprovedOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    application, venue, member, welcome = await service.approve(ref, who, body)
    background.add_task(emails.enqueue, welcome)
    return CustomResponse(
        message=f"Approved. {member.email} will get a link to set their password.",
        data=ApprovedOut(
            application=ApplicationOut.model_validate(application),
            venue_id=venue.id,
            venue_code=venue.venue_code,
            venue_slug=venue.slug,
            owner_email=member.email,
        ),
    )


@router.post(
    "/{ref}/reject",
    dependencies=[allow(Module.VENUE_APPLICATIONS, Action.EDIT)],
    response_model=CustomResponse[ApplicationOut],
    summary="Reject, optionally emailing the applicant",
)
async def reject(
    ref: str,
    body: RejectIn,
    request: Request,
    admin: CurrentAdmin,
    service: ReviewServiceDep,
    background: BackgroundTasks,
    emails: EmailQueueDep,
) -> CustomResponse[ApplicationOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    application, notice = await service.reject(ref, who, body)
    if notice is not None:
        background.add_task(emails.enqueue, notice)
    return CustomResponse(message="Rejected.", data=ApplicationOut.model_validate(application))
