"""`/venue/profile` and `/venue/billing`: the logged-in owner's own place (venues/profile.py)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.common.dependencies import DBSession
from app.common.permissions import Action
from app.common.schemas import CustomResponse
from app.modules.audit.models import ActorType
from app.modules.audit.service import actor
from app.modules.auth.dependencies import CurrentVenueMember, venue_allow
from app.modules.venues.permissions import VenueModule
from app.modules.venues.profile import VenueProfileService
from app.modules.venues.schemas import VenueBillingOut, VenueProfileOut, VenueProfileUpdate

router = APIRouter(prefix="/venue", tags=["Venue profile"])


def get_profile_service(session: DBSession) -> VenueProfileService:
    return VenueProfileService(session)


ProfileDep = Annotated[VenueProfileService, Depends(get_profile_service)]


@router.get(
    "/profile",
    dependencies=[venue_allow(VenueModule.PROFILE, Action.VIEW)],
    response_model=CustomResponse[VenueProfileOut],
    summary="My place",
)
async def profile(
    member: CurrentVenueMember, venues: ProfileDep
) -> CustomResponse[VenueProfileOut]:
    return CustomResponse(message="OK", data=await venues.profile(member))


@router.patch(
    "/profile",
    dependencies=[venue_allow(VenueModule.PROFILE, Action.EDIT)],
    response_model=CustomResponse[VenueProfileOut],
    summary="Edit my place: name, description, address, landmark, area, opening hours",
)
async def update_profile(
    body: VenueProfileUpdate, request: Request, member: CurrentVenueMember, venues: ProfileDep
) -> CustomResponse[VenueProfileOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    return CustomResponse(message="Saved.", data=await venues.update(member, body, who=who))


@router.get(
    "/billing",
    dependencies=[venue_allow(VenueModule.BILLING, Action.VIEW)],
    response_model=CustomResponse[VenueBillingOut],
    summary="What I pay: nothing in the first 3 months, and my founding discount",
)
async def billing(
    member: CurrentVenueMember, venues: ProfileDep
) -> CustomResponse[VenueBillingOut]:
    return CustomResponse(message="OK", data=await venues.billing(member))
