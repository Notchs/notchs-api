"""`/venue/rewards`: the logged-in venue's own rewards (`nx_venue_*` cookies).
`/admin/rewards`: the Notchs team reviews them; reviewers may approve and turn down, only the
role `admin` switches rewards on for a venue."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, status

from app.common.dependencies import DBSession, Pagination
from app.common.schemas import CustomResponse, PaginatedResponse
from app.modules.audit.models import ActorType
from app.modules.audit.service import actor
from app.modules.auth.dependencies import CurrentAdmin, CurrentFullAdmin, CurrentVenueMember
from app.modules.rewards.models import RewardStatus
from app.modules.rewards.schemas import (
    AccessRequestOut,
    AccessRequestRow,
    AdminRewardOut,
    RewardIn,
    RewardOut,
    RewardSwitchIn,
    TurnDownIn,
    VenueRewardsOut,
    VenueRewardsStateOut,
    VenueRewardsSwitchIn,
)
from app.modules.rewards.service import RewardService, reward_out

venue_router = APIRouter(prefix="/venue/rewards", tags=["Venue rewards"])
admin_router = APIRouter(prefix="/admin", tags=["Admin: rewards"])

RewardCode = Annotated[str, Path(pattern=r"^RWD-[0-9A-Z]{8}$")]
VenueCode = Annotated[str, Path(pattern=r"^VEN-[0-9A-Z]{8}$")]


def get_reward_service(session: DBSession) -> RewardService:
    return RewardService(session)


RewardServiceDep = Annotated[RewardService, Depends(get_reward_service)]


# --- venues -----------------------------------------------------------------------------------


@venue_router.get(
    "",
    response_model=CustomResponse[VenueRewardsOut],
    summary="Rewards on or off, the rules, this month's numbers and the venue's rewards",
)
async def venue_rewards(
    member: CurrentVenueMember, service: RewardServiceDep
) -> CustomResponse[VenueRewardsOut]:
    return CustomResponse(message="OK", data=await service.overview(member.venue_id))


@venue_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=CustomResponse[RewardOut],
    summary="Suggest a reward; it waits for the Notchs team's approval",
)
async def suggest_reward(
    body: RewardIn, request: Request, member: CurrentVenueMember, service: RewardServiceDep
) -> CustomResponse[RewardOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    reward = await service.suggest(member.venue_id, body, who)
    return CustomResponse(message="Sent for approval.", data=reward_out(reward))


@venue_router.post(
    "/{reward_code}/send-again",
    response_model=CustomResponse[RewardOut],
    summary="Edit a turned-down reward and send it for approval again",
)
async def send_reward_again(
    reward_code: RewardCode,
    body: RewardIn,
    request: Request,
    member: CurrentVenueMember,
    service: RewardServiceDep,
) -> CustomResponse[RewardOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    reward = await service.send_again(member.venue_id, reward_code, body, who)
    return CustomResponse(message="Sent for approval.", data=reward_out(reward))


@venue_router.patch(
    "/{reward_code}",
    response_model=CustomResponse[RewardOut],
    summary="Switch an approved reward on or off",
)
async def switch_reward(
    reward_code: RewardCode,
    body: RewardSwitchIn,
    request: Request,
    member: CurrentVenueMember,
    service: RewardServiceDep,
) -> CustomResponse[RewardOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    reward = await service.switch(member.venue_id, reward_code, body.is_on, who)
    return CustomResponse(message="Saved.", data=reward_out(reward))


@venue_router.post(
    "/access-request",
    response_model=CustomResponse[AccessRequestOut],
    summary="Ask the Notchs team for rewards (early access)",
)
async def request_rewards(
    request: Request, member: CurrentVenueMember, service: RewardServiceDep
) -> CustomResponse[AccessRequestOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    data = await service.request_access(member.venue_id, who)
    return CustomResponse(message="Noted. The Notchs team will call you about rewards.", data=data)


# --- Notchs team ------------------------------------------------------------------------------


@admin_router.get(
    "/rewards",
    response_model=CustomResponse[PaginatedResponse[AdminRewardOut]],
    summary="Rewards to review (pending, oldest first), or live or turned-down ones",
)
async def rewards_for_review(
    _: CurrentAdmin,
    service: RewardServiceDep,
    pagination: Pagination,
    status: RewardStatus = RewardStatus.PENDING,
) -> CustomResponse[PaginatedResponse[AdminRewardOut]]:
    return CustomResponse(message="OK", data=await service.for_review(status, pagination))


@admin_router.post(
    "/rewards/{reward_code}/approve",
    response_model=CustomResponse[AdminRewardOut],
    summary="Approve a reward: live, and off until the venue switches it on",
)
async def approve_reward(
    reward_code: RewardCode, request: Request, admin: CurrentAdmin, service: RewardServiceDep
) -> CustomResponse[AdminRewardOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    return CustomResponse(message="Approved.", data=await service.approve(reward_code, who))


@admin_router.post(
    "/rewards/{reward_code}/turn-down",
    response_model=CustomResponse[AdminRewardOut],
    summary="Turn a reward down, with a note the venue sees",
)
async def turn_down_reward(
    reward_code: RewardCode,
    body: TurnDownIn,
    request: Request,
    admin: CurrentAdmin,
    service: RewardServiceDep,
) -> CustomResponse[AdminRewardOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    data = await service.turn_down(reward_code, body.review_note, who)
    return CustomResponse(message="Turned down.", data=data)


@admin_router.get(
    "/rewards/access-requests",
    response_model=CustomResponse[PaginatedResponse[AccessRequestRow]],
    summary="Venues that asked for rewards and don't have them yet, oldest first",
)
async def rewards_access_requests(
    _: CurrentFullAdmin, service: RewardServiceDep, pagination: Pagination
) -> CustomResponse[PaginatedResponse[AccessRequestRow]]:
    return CustomResponse(message="OK", data=await service.access_requests(pagination))


@admin_router.patch(
    "/venues/{venue_code}/rewards",
    response_model=CustomResponse[VenueRewardsStateOut],
    summary="Switch rewards on or off for a venue",
)
async def switch_venue_rewards(
    venue_code: VenueCode,
    body: VenueRewardsSwitchIn,
    request: Request,
    admin: CurrentFullAdmin,
    service: RewardServiceDep,
) -> CustomResponse[VenueRewardsStateOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    data = await service.switch_venue(venue_code, body.rewards_enabled, who)
    return CustomResponse(message="Saved.", data=data)
