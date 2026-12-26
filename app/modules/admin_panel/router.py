"""`/admin/*` for the Notchs team (admin login, `nx_admin_*` cookies). Each endpoint needs its
tick in the person's role (admin_users/permissions.py); system status needs the Admin role."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Path, Query, Request

from app.clients.email import EmailClient, get_email_client
from app.clients.google_maps import GoogleMapsClient, get_google_maps_client
from app.common.dependencies import DBSession, Pagination, RedisClient
from app.common.schemas import CustomResponse, PaginatedResponse
from app.jobs.email import EmailQueue, get_email_queue
from app.modules.admin_panel.redemptions import RedemptionsService
from app.modules.admin_panel.schemas import (
    AdminCustomerRow,
    AdminNotchRow,
    AdminRedemptionsOut,
    AdminScansOut,
    AdminVenueDetailOut,
    AdminVenueRedemptionsOut,
    AdminVenueRow,
    CustomerDeleteIn,
    CustomerStatusIn,
    OverviewOut,
    RevokeIn,
    VenueLocationIn,
    VenueLocationOut,
    VenueLoginEmailIn,
    VenueStatusIn,
    VenueUnblockOut,
)
from app.modules.admin_panel.service import AdminPanelService
from app.modules.admin_panel.system import (
    SystemStatusOut,
    TestEmailOut,
    send_test_email,
    system_status,
)
from app.modules.admin_panel.venue_logins import VenueLoginHelpService
from app.modules.admin_users.permissions import Action, Module
from app.modules.audit.models import ActorType
from app.modules.audit.service import actor
from app.modules.auth.dependencies import CurrentAdmin, CurrentFullAdmin, allow
from app.modules.rewards.models import RedemptionStatus
from app.modules.scans.models import VisitStatus
from app.modules.users.models import UserStatus
from app.modules.venue_insights.schemas import Range
from app.modules.venues.models import VenueStatus
from app.modules.venues.schemas import VenueProfileUpdate

router = APIRouter(prefix="/admin", tags=["Admin panel"])

VenueCode = Annotated[str, Path(pattern=r"^VEN-[0-9A-Z]{8}$")]
Search = Annotated[str | None, Query(min_length=1, max_length=60)]


def get_admin_panel_service(session: DBSession, redis: RedisClient) -> AdminPanelService:
    return AdminPanelService(session, redis)


PanelDep = Annotated[AdminPanelService, Depends(get_admin_panel_service)]


def get_venue_login_help(session: DBSession, redis: RedisClient) -> VenueLoginHelpService:
    return VenueLoginHelpService(session, redis)


LoginHelpDep = Annotated[VenueLoginHelpService, Depends(get_venue_login_help)]


def get_redemptions_service(session: DBSession) -> RedemptionsService:
    return RedemptionsService(session)


RedemptionsDep = Annotated[RedemptionsService, Depends(get_redemptions_service)]
EmailQueueDep = Annotated[EmailQueue, Depends(get_email_queue)]


@router.get(
    "/overview",
    dependencies=[allow(Module.DASHBOARD, Action.VIEW)],
    response_model=CustomResponse[OverviewOut],
    summary="Real totals",
)
async def overview(_: CurrentAdmin, panel: PanelDep) -> CustomResponse[OverviewOut]:
    return CustomResponse(message="OK", data=await panel.overview())


@router.get(
    "/venues",
    dependencies=[allow(Module.VENUES, Action.VIEW)],
    response_model=CustomResponse[PaginatedResponse[AdminVenueRow]],
    summary="Venues, newest first, with their counter phone and Notch counts",
)
async def venues(
    _: CurrentAdmin,
    panel: PanelDep,
    pagination: Pagination,
    status: VenueStatus | None = None,
    q: Search = None,
) -> CustomResponse[PaginatedResponse[AdminVenueRow]]:
    return CustomResponse(message="OK", data=await panel.venues(pagination, status=status, q=q))


@router.get(
    "/venues/{venue_code}",
    dependencies=[allow(Module.VENUES, Action.VIEW)],
    response_model=CustomResponse[AdminVenueDetailOut],
    summary="Everything about one venue: profile, status, counter phone, logins and Notch counts",
)
async def venue_detail(
    venue_code: VenueCode, _: CurrentAdmin, panel: PanelDep
) -> CustomResponse[AdminVenueDetailOut]:
    return CustomResponse(message="OK", data=await panel.venue_detail(venue_code))


@router.get(
    "/venues/{venue_code}/scans",
    dependencies=[allow(Module.VENUES, Action.VIEW)],
    response_model=CustomResponse[AdminScansOut],
    summary="A venue's scan attempts over 7 or 30 days: totals, and each attempt by @handle",
)
async def venue_scans(
    venue_code: VenueCode, _: CurrentAdmin, panel: PanelDep, range: Range = Range.WEEK
) -> CustomResponse[AdminScansOut]:
    return CustomResponse(message="OK", data=await panel.venue_scans(venue_code, range))


@router.patch(
    "/venues/{venue_code}",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[AdminVenueDetailOut],
    summary="Fix a venue's details: the fields the venue edits itself (never its kind of place)",
)
async def update_venue(
    venue_code: VenueCode,
    body: VenueProfileUpdate,
    request: Request,
    admin: CurrentAdmin,
    panel: PanelDep,
) -> CustomResponse[AdminVenueDetailOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    return CustomResponse(message="Saved.", data=await panel.update_venue(who, venue_code, body))


# --- helping the owner get in (admin_panel/venue_logins.py) -----------------------------------


@router.post(
    "/venues/{venue_code}/owner/send-link",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[None],
    summary="Email the owner a new set-password link (older links stop working)",
)
async def send_owner_link(
    venue_code: VenueCode,
    request: Request,
    admin: CurrentAdmin,
    help_: LoginHelpDep,
    background: BackgroundTasks,
    emails: EmailQueueDep,
) -> CustomResponse[None]:
    message = await help_.send_link(actor(request, ActorType.ADMIN, admin.id), venue_code)
    background.add_task(emails.enqueue, message)  # after the request is saved
    return CustomResponse(message="Sent. The link works once.")


@router.put(
    "/venues/{venue_code}/owner/email",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[None],
    summary="Fix the owner's email; their password is cleared and the new address gets a link",
)
async def change_owner_email(
    venue_code: VenueCode,
    body: VenueLoginEmailIn,
    request: Request,
    admin: CurrentAdmin,
    help_: LoginHelpDep,
    background: BackgroundTasks,
    emails: EmailQueueDep,
) -> CustomResponse[None]:
    who = actor(request, ActorType.ADMIN, admin.id)
    message = await help_.change_email(who, venue_code, body.email)
    background.add_task(emails.enqueue, message)
    return CustomResponse(message="Saved. The new address will get a link to set a password.")


@router.post(
    "/venues/{venue_code}/owner/sign-out",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[None],
    summary="Log the owner out on every phone and computer",
)
async def sign_owner_out(
    venue_code: VenueCode, request: Request, admin: CurrentAdmin, help_: LoginHelpDep
) -> CustomResponse[None]:
    await help_.sign_out(actor(request, ActorType.ADMIN, admin.id), venue_code)
    return CustomResponse(message="Logged out everywhere.")


@router.post(
    "/venues/{venue_code}/owner/unblock",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[VenueUnblockOut],
    summary="Let the owner try their password again now, after too many wrong tries",
)
async def unblock_owner(
    venue_code: VenueCode, request: Request, admin: CurrentAdmin, help_: LoginHelpDep
) -> CustomResponse[VenueUnblockOut]:
    was_blocked = await help_.unblock(actor(request, ActorType.ADMIN, admin.id), venue_code)
    return CustomResponse(
        message="Unblocked." if was_blocked else "Nothing to unblock.",
        data=VenueUnblockOut(was_blocked=was_blocked),
    )


@router.patch(
    "/venues/{venue_code}/status",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[None],
    summary="Pause, resume or close a venue",
)
async def set_venue_status(
    venue_code: VenueCode,
    body: VenueStatusIn,
    request: Request,
    admin: CurrentAdmin,
    panel: PanelDep,
) -> CustomResponse[None]:
    who = actor(request, ActorType.ADMIN, admin.id)
    await panel.set_venue_status(who, venue_code, body.status, reason=body.reason)
    return CustomResponse(message="Saved.")


@router.patch(
    "/venues/{venue_code}/location",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[VenueLocationOut],
    summary="Set where a venue is, from its Google Maps link or coordinates, and its area",
)
async def set_venue_location(
    venue_code: VenueCode,
    body: VenueLocationIn,
    request: Request,
    admin: CurrentAdmin,
    panel: PanelDep,
    maps: Annotated[GoogleMapsClient, Depends(get_google_maps_client)],
) -> CustomResponse[VenueLocationOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    data = await panel.set_venue_location(who, venue_code, body, maps)
    return CustomResponse(message="Saved.", data=data)


@router.get(
    "/notchs",
    dependencies=[allow(Module.NOTCHS, Action.VIEW)],
    response_model=CustomResponse[PaginatedResponse[AdminNotchRow]],
    summary="Every Notch, newest first",
)
async def notchs(
    _: CurrentAdmin,
    panel: PanelDep,
    pagination: Pagination,
    venue_code: Annotated[str | None, Query(pattern=r"^VEN-[0-9A-Z]{8}$")] = None,
    status: VisitStatus | None = None,
) -> CustomResponse[PaginatedResponse[AdminNotchRow]]:
    return CustomResponse(
        message="OK", data=await panel.notchs(pagination, venue_code=venue_code, status=status)
    )


@router.post(
    "/venues/{venue_code}/notchs/{notch_no}/revoke",
    dependencies=[allow(Module.NOTCHS, Action.DELETE)],
    response_model=CustomResponse[AdminNotchRow],
    summary="Remove a fraudulent Notch (it stops counting everywhere)",
)
async def revoke(
    venue_code: VenueCode,
    notch_no: Annotated[int, Path(ge=1)],
    body: RevokeIn,
    request: Request,
    admin: CurrentAdmin,
    panel: PanelDep,
) -> CustomResponse[AdminNotchRow]:
    who = actor(request, ActorType.ADMIN, admin.id)
    return CustomResponse(
        message="Notch removed.",
        data=await panel.revoke(who, venue_code, notch_no, body.reason),
    )


@router.get(
    "/redemptions",
    dependencies=[allow(Module.REDEMPTIONS, Action.VIEW)],
    response_model=CustomResponse[AdminRedemptionsOut],
    summary="Reward claims at every venue, newest first, with totals (view only)",
)
async def redemptions(
    _: CurrentAdmin,
    claims: RedemptionsDep,
    pagination: Pagination,
    venue_code: Annotated[str | None, Query(pattern=r"^VEN-[0-9A-Z]{8}$")] = None,
    status: RedemptionStatus | None = None,
    handle: Annotated[str | None, Query(pattern=r"^@?[a-z0-9._]{3,30}$")] = None,
    since: date | None = None,
    until: date | None = None,
) -> CustomResponse[AdminRedemptionsOut]:
    data = await claims.list(
        pagination,
        venue_code=venue_code,
        status=status,
        handle=handle.removeprefix("@") if handle else None,
        since=since,
        until=until,
    )
    return CustomResponse(message="OK", data=data)


@router.get(
    "/venues/{venue_code}/redemptions",
    dependencies=[allow(Module.REDEMPTIONS, Action.VIEW)],
    response_model=CustomResponse[AdminVenueRedemptionsOut],
    summary="A venue's reward claims over the last 30 days, with warning signs (view only)",
)
async def venue_redemptions(
    venue_code: VenueCode, _: CurrentAdmin, claims: RedemptionsDep
) -> CustomResponse[AdminVenueRedemptionsOut]:
    return CustomResponse(message="OK", data=await claims.venue_summary(venue_code))


@router.get(
    "/customers",
    dependencies=[allow(Module.CUSTOMERS, Action.VIEW)],
    response_model=CustomResponse[PaginatedResponse[AdminCustomerRow]],
    summary="Customers by handle, newest first (only the last 4 digits of the phone number)",
)
async def customers(
    _: CurrentAdmin,
    panel: PanelDep,
    pagination: Pagination,
    status: UserStatus | None = None,
    q: Search = None,
) -> CustomResponse[PaginatedResponse[AdminCustomerRow]]:
    return CustomResponse(message="OK", data=await panel.customers(pagination, status=status, q=q))


@router.patch(
    "/customers/{handle}/status",
    dependencies=[allow(Module.CUSTOMERS, Action.EDIT)],
    response_model=CustomResponse[None],
    summary="Block or unblock a customer",
)
async def set_customer_status(
    handle: Annotated[str, Path(pattern=r"^[a-z0-9._]{3,30}$")],
    body: CustomerStatusIn,
    request: Request,
    admin: CurrentAdmin,
    panel: PanelDep,
) -> CustomResponse[None]:
    who = actor(request, ActorType.ADMIN, admin.id)
    await panel.set_customer_status(who, handle, body.status, reason=body.reason)
    return CustomResponse(message="Saved.")


@router.post(
    "/customers/{handle}/delete",
    dependencies=[allow(Module.CUSTOMERS, Action.DELETE)],
    response_model=CustomResponse[None],
    summary="Delete a customer's account for good, when they ask support (type their handle)",
)
async def delete_customer_account(
    handle: Annotated[str, Path(pattern=r"^[a-z0-9._]{3,30}$")],
    body: CustomerDeleteIn,
    request: Request,
    admin: CurrentAdmin,
    panel: PanelDep,
) -> CustomResponse[None]:
    who = actor(request, ActorType.ADMIN, admin.id)
    await panel.delete_customer(who, handle, body.confirm)
    return CustomResponse(message="Deleted. Their visits stay, anonymous.")


@router.get(
    "/system",
    response_model=CustomResponse[SystemStatusOut],
    summary="Whether email, WhatsApp and the bot check are really switched on (no secrets)",
)
async def system(_: CurrentFullAdmin) -> CustomResponse[SystemStatusOut]:
    return CustomResponse(message="OK", data=system_status())


@router.post(
    "/system/test-email",
    response_model=CustomResponse[TestEmailOut],
    summary="Send a test email to my own address now; a failure says why",
)
async def test_email(
    admin: CurrentFullAdmin,
    redis: RedisClient,
    email_client: Annotated[EmailClient, Depends(get_email_client)],
) -> CustomResponse[TestEmailOut]:
    result = await send_test_email(admin, redis, email_client)
    message = (
        "Emails are in dry-run mode: this one was only written to the server log."
        if result.mode == "dry_run"
        else f"Sent to {result.sent_to}. Check your inbox (and spam)."
    )
    return CustomResponse(message=message, data=result)
