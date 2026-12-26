"""`/venue/rewards`: the logged-in venue's own rewards (`nx_venue_*` cookies).
`/venue/redemptions`: the counter checks a customer's code, then gives or rejects the reward.
`/me/rewards`, `/me/rewards/history`, `/me/rewards/{code}/claim` and `/me/redemptions/{code}`: a
customer's points and rewards at each place, claiming one, and what happened to their claims.
`/admin/rewards`: the Notchs team reviews them; reviewers may approve and turn down, only the
role `admin` switches rewards on for a venue."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response, status

from app.common.dependencies import DBSession, Pagination, RedisClient
from app.common.permissions import Action
from app.common.schemas import CustomResponse, PaginatedResponse
from app.modules.admin_users.permissions import Module
from app.modules.audit.models import ActorType
from app.modules.audit.service import actor
from app.modules.auth.dependencies import (
    CurrentAdmin,
    CurrentUser,
    CurrentVenueMember,
    allow,
    venue_allow,
)
from app.modules.rewards.customer import CustomerRewardsService
from app.modules.rewards.models import RewardStatus
from app.modules.rewards.redemptions import RedemptionService
from app.modules.rewards.schemas import (
    AccessRequestOut,
    AccessRequestRow,
    AdminRewardOut,
    CodeCheckIn,
    CodeCheckOut,
    MyRedemptionOut,
    MyRewardsOut,
    RedemptionOut,
    RejectIn,
    RewardHistoryOut,
    RewardIn,
    RewardOut,
    RewardSwitchIn,
    TurnDownIn,
    VenueRedemptionsOut,
    VenueRewardsOut,
    VenueRewardsStateOut,
    VenueRewardsSwitchIn,
)
from app.modules.rewards.service import RewardService, reward_out
from app.modules.venues.permissions import VenueModule

venue_router = APIRouter(prefix="/venue/rewards", tags=["Venue rewards"])
counter_router = APIRouter(prefix="/venue/redemptions", tags=["Venue rewards"])
customer_router = APIRouter(prefix="/me", tags=["Passport rewards"])
admin_router = APIRouter(prefix="/admin", tags=["Admin: rewards"])

RewardCode = Annotated[str, Path(pattern=r"^RWD-[0-9A-Z]{8}$")]
RedemptionCode = Annotated[str, Path(pattern=r"^RDM-[0-9A-Z]{8}$")]
VenueCode = Annotated[str, Path(pattern=r"^VEN-[0-9A-Z]{8}$")]


def get_reward_service(session: DBSession) -> RewardService:
    return RewardService(session)


RewardServiceDep = Annotated[RewardService, Depends(get_reward_service)]


def get_redemption_service(session: DBSession, redis: RedisClient) -> RedemptionService:
    return RedemptionService(session, redis)


RedemptionServiceDep = Annotated[RedemptionService, Depends(get_redemption_service)]


def get_customer_rewards_service(session: DBSession) -> CustomerRewardsService:
    return CustomerRewardsService(session)


CustomerRewardsDep = Annotated[CustomerRewardsService, Depends(get_customer_rewards_service)]


# --- venues -----------------------------------------------------------------------------------


@venue_router.get(
    "",
    dependencies=[venue_allow(VenueModule.REWARDS, Action.VIEW)],
    response_model=CustomResponse[VenueRewardsOut],
    summary="Rewards on or off, the rules, this month's numbers and the venue's rewards",
)
async def venue_rewards(
    member: CurrentVenueMember, service: RewardServiceDep
) -> CustomResponse[VenueRewardsOut]:
    return CustomResponse(message="OK", data=await service.overview(member.venue_id))


@venue_router.post(
    "",
    dependencies=[venue_allow(VenueModule.REWARDS, Action.CREATE)],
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
    dependencies=[venue_allow(VenueModule.REWARDS, Action.EDIT)],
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
    dependencies=[venue_allow(VenueModule.REWARDS, Action.EDIT)],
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
    dependencies=[venue_allow(VenueModule.REWARDS, Action.CREATE)],
    response_model=CustomResponse[AccessRequestOut],
    summary="Ask the Notchs team for rewards (early access)",
)
async def request_rewards(
    request: Request, member: CurrentVenueMember, service: RewardServiceDep
) -> CustomResponse[AccessRequestOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    data = await service.request_access(member.venue_id, who)
    return CustomResponse(message="Noted. The Notchs team will call you about rewards.", data=data)


# --- the counter ------------------------------------------------------------------------------


@counter_router.get(
    "",
    dependencies=[venue_allow(VenueModule.REDEMPTIONS, Action.VIEW)],
    response_model=CustomResponse[VenueRedemptionsOut],
    summary="Today's claimed rewards, newest first, and how many codes are waiting",
)
async def todays_redemptions(
    member: CurrentVenueMember, service: RedemptionServiceDep
) -> CustomResponse[VenueRedemptionsOut]:
    return CustomResponse(message="OK", data=await service.today(member.venue_id))


@counter_router.post(
    "/check",
    dependencies=[venue_allow(VenueModule.REDEMPTIONS, Action.EDIT)],
    response_model=CustomResponse[CodeCheckOut],
    summary="Check a customer's 4-digit code: valid, expired or unknown (this place only)",
)
async def check_code(
    body: CodeCheckIn, member: CurrentVenueMember, service: RedemptionServiceDep
) -> CustomResponse[CodeCheckOut]:
    return CustomResponse(message="OK", data=await service.check(member, body.code))


@counter_router.post(
    "/{redemption_code}/give",
    dependencies=[venue_allow(VenueModule.REDEMPTIONS, Action.EDIT)],
    response_model=CustomResponse[RedemptionOut],
    summary="Hand the reward over: the locked points are spent",
)
async def give_reward(
    redemption_code: RedemptionCode,
    request: Request,
    member: CurrentVenueMember,
    service: RedemptionServiceDep,
) -> CustomResponse[RedemptionOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    data = await service.give(member, redemption_code, who)
    return CustomResponse(message="Given.", data=data)


@counter_router.post(
    "/{redemption_code}/reject",
    dependencies=[venue_allow(VenueModule.REDEMPTIONS, Action.EDIT)],
    response_model=CustomResponse[RedemptionOut],
    summary="Refuse the reward, with a reason: the points go back to the customer",
)
async def reject_reward(
    redemption_code: RedemptionCode,
    body: RejectIn,
    request: Request,
    member: CurrentVenueMember,
    service: RedemptionServiceDep,
) -> CustomResponse[RedemptionOut]:
    who = actor(request, ActorType.VENUE_MEMBER, member.id)
    data = await service.reject(member, redemption_code, body.reason, who)
    return CustomResponse(message="Rejected. The points went back.", data=data)


# --- customers --------------------------------------------------------------------------------


@customer_router.get(
    "/rewards",
    response_model=CustomResponse[MyRewardsOut],
    summary="My points and rewards at each place I've been notched (ready ones first)",
)
async def my_rewards(
    user: CurrentUser, service: CustomerRewardsDep
) -> CustomResponse[MyRewardsOut]:
    return CustomResponse(message="OK", data=await service.places(user))


@customer_router.get(
    "/rewards/history",
    response_model=CustomResponse[PaginatedResponse[RewardHistoryOut]],
    summary="My finished claims, newest first: given, or points back with the reason",
)
async def my_rewards_history(
    user: CurrentUser, service: CustomerRewardsDep, pagination: Pagination
) -> CustomResponse[PaginatedResponse[RewardHistoryOut]]:
    return CustomResponse(message="OK", data=await service.history(user, pagination))


@customer_router.post(
    "/rewards/{reward_code}/claim",
    response_model=CustomResponse[MyRedemptionOut],
    summary="Claim a reward at the counter: locks the points, gives a 4-digit code for 10 min",
)
async def claim_reward(
    reward_code: RewardCode,
    request: Request,
    response: Response,
    user: CurrentUser,
    service: RedemptionServiceDep,
) -> CustomResponse[MyRedemptionOut]:
    who = actor(request, ActorType.USER, user.id)
    data, is_new = await service.claim(user, reward_code, who)
    response.status_code = status.HTTP_201_CREATED if is_new else status.HTTP_200_OK
    return CustomResponse(message="Show this code at the counter.", data=data)


@customer_router.get(
    "/redemptions/{redemption_code}",
    response_model=CustomResponse[MyRedemptionOut],
    summary="One of my claims: its code, and whether it was given, rejected or ran out",
)
async def my_redemption(
    redemption_code: RedemptionCode, user: CurrentUser, service: RedemptionServiceDep
) -> CustomResponse[MyRedemptionOut]:
    return CustomResponse(message="OK", data=await service.mine(user, redemption_code))


# --- Notchs team ------------------------------------------------------------------------------


@admin_router.get(
    "/rewards",
    dependencies=[allow(Module.REWARDS, Action.VIEW)],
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
    dependencies=[allow(Module.REWARDS, Action.EDIT)],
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
    dependencies=[allow(Module.REWARDS, Action.EDIT)],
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
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[PaginatedResponse[AccessRequestRow]],
    summary="Venues that asked for rewards and don't have them yet, oldest first",
)
async def rewards_access_requests(
    _: CurrentAdmin, service: RewardServiceDep, pagination: Pagination
) -> CustomResponse[PaginatedResponse[AccessRequestRow]]:
    return CustomResponse(message="OK", data=await service.access_requests(pagination))


@admin_router.patch(
    "/venues/{venue_code}/rewards",
    dependencies=[allow(Module.VENUES, Action.EDIT)],
    response_model=CustomResponse[VenueRewardsStateOut],
    summary="Switch rewards on or off for a venue",
)
async def switch_venue_rewards(
    venue_code: VenueCode,
    body: VenueRewardsSwitchIn,
    request: Request,
    admin: CurrentAdmin,
    service: RewardServiceDep,
) -> CustomResponse[VenueRewardsStateOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    data = await service.switch_venue(venue_code, body.rewards_enabled, who)
    return CustomResponse(message="Saved.", data=data)
