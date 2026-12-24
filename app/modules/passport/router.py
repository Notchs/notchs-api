"""`/me`: the logged-in customer's passport (WhatsApp login link, `nx_user_*` cookies).

Rank and leaderboard visibility stay in `/leaderboards/me`.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile

from app.clients.storage import PhotoStorage, get_photo_storage
from app.common.dependencies import DBSession, RedisClient
from app.common.schemas import CustomResponse, PaginatedResponse
from app.modules.audit.models import ActorType
from app.modules.audit.service import Actor, actor
from app.modules.auth.cookies import clear_session_cookies
from app.modules.auth.dependencies import CurrentUser
from app.modules.auth.enums import SubjectType
from app.modules.passport.exceptions import PhoneChangeRateLimitedException
from app.modules.passport.schemas import (
    CategoryPlacesOut,
    CityNotchsOut,
    DeleteMeIn,
    HomeOut,
    MeOut,
    MeUpdate,
    NotchOut,
    PhoneChangeOut,
    RewardOut,
)
from app.modules.passport.service import PassportService
from app.modules.users.deletion import delete_customer
from app.modules.users.models import User
from app.modules.users.phone_change import COMMAND, PhoneChangeService
from app.modules.users.photos import MAX_UPLOAD_BYTES

router = APIRouter(prefix="/me", tags=["Passport"])


def get_passport_service(
    session: DBSession,
    redis: RedisClient,
    storage: Annotated[PhotoStorage, Depends(get_photo_storage)],
) -> PassportService:
    return PassportService(session, storage, redis)


PassportDep = Annotated[PassportService, Depends(get_passport_service)]


def _me(request: Request, user: User) -> Actor:
    """The customer, for the audit log."""
    return actor(request, ActorType.USER, user.id)


@router.get("", response_model=CustomResponse[MeOut], summary="My profile and totals")
async def me(user: CurrentUser, passport: PassportDep) -> CustomResponse[MeOut]:
    return CustomResponse(message="OK", data=await passport.me(user))


@router.patch(
    "",
    response_model=CustomResponse[MeOut],
    summary="Change my name, area, theme, Instagram (and whether venues see it) or date of birth",
)
async def update_me(
    body: MeUpdate, request: Request, user: CurrentUser, passport: PassportDep
) -> CustomResponse[MeOut]:
    data = await passport.update_me(user, body, who=_me(request, user))
    return CustomResponse(message="Saved.", data=data)


@router.get(
    "/notches",
    response_model=CustomResponse[PaginatedResponse[NotchOut]],
    summary="My Notchs, newest first",
)
async def notches(
    user: CurrentUser,
    passport: PassportDep,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> CustomResponse[PaginatedResponse[NotchOut]]:
    return CustomResponse(message="OK", data=await passport.notches(user, page, size))


@router.get(
    "/places",
    response_model=CustomResponse[list[CategoryPlacesOut]],
    summary="Places I've visited, by kind (cafés, restaurants, turfs...)",
)
async def places(
    user: CurrentUser, passport: PassportDep
) -> CustomResponse[list[CategoryPlacesOut]]:
    return CustomResponse(message="OK", data=await passport.places(user))


@router.get(
    "/notches/by-location",
    response_model=CustomResponse[list[CityNotchsOut]],
    summary="My Notchs by city and area",
)
async def notches_by_location(
    user: CurrentUser, passport: PassportDep
) -> CustomResponse[list[CityNotchsOut]]:
    return CustomResponse(message="OK", data=await passport.notchs_by_location(user))


@router.put(
    "/photo",
    response_model=CustomResponse[MeOut],
    summary="Upload or replace my profile picture (JPG, PNG or WebP, up to 5 MB)",
)
async def set_photo(
    request: Request,
    user: CurrentUser,
    passport: PassportDep,
    photo: Annotated[UploadFile, File(description="The picture")],
) -> CustomResponse[MeOut]:
    # Never more than one byte past the limit is read, whatever the client sends.
    data = await photo.read(MAX_UPLOAD_BYTES + 1)
    saved = await passport.set_photo(user, data, who=_me(request, user))
    return CustomResponse(message="Saved.", data=saved)


@router.delete("/photo", response_model=CustomResponse[MeOut], summary="Remove my profile picture")
async def remove_photo(
    request: Request, user: CurrentUser, passport: PassportDep
) -> CustomResponse[MeOut]:
    data = await passport.remove_photo(user, who=_me(request, user))
    return CustomResponse(message="Removed.", data=data)


@router.get(
    "/home",
    response_model=CustomResponse[HomeOut],
    summary="My home page: Notchs this month, rank, the place I'm closest to Regular at, "
    "and a place trending near me I haven't been to",
)
async def home(user: CurrentUser, passport: PassportDep) -> CustomResponse[HomeOut]:
    return CustomResponse(message="OK", data=await passport.home(user))


@router.get(
    "/reward",
    response_model=CustomResponse[RewardOut],
    summary="This month's progress to the free-food reward (5 new cafés)",
)
async def reward(user: CurrentUser, passport: PassportDep) -> CustomResponse[RewardOut]:
    return CustomResponse(message="OK", data=await passport.reward(user))


@router.post(
    "/phone-change",
    response_model=CustomResponse[PhoneChangeOut],
    summary="A code to move my account to a new number: send it from that number on WhatsApp",
)
async def phone_change(
    request: Request, user: CurrentUser, session: DBSession, redis: RedisClient
) -> CustomResponse[PhoneChangeOut]:
    started = await PhoneChangeService(session, redis).start(user, who=_me(request, user))
    if started is None:
        raise PhoneChangeRateLimitedException()
    return CustomResponse(
        message="Send this from your new number within 10 minutes.",
        data=PhoneChangeOut(
            message=f"{COMMAND} {started.code}",
            expires_at=started.expires_at,
            whatsapp_link=started.whatsapp_link,
        ),
    )


@router.post(
    "/delete",
    response_model=CustomResponse[None],
    summary='Delete my account for good (send {"confirm": "DELETE"}); logs me out',
)
async def delete_me(
    body: DeleteMeIn,
    request: Request,
    user: CurrentUser,
    session: DBSession,
    redis: RedisClient,
    response: Response,
) -> CustomResponse[None]:
    await delete_customer(session, redis, user.id, who=_me(request, user))
    clear_session_cookies(response, SubjectType.USER)
    return CustomResponse(message="Your account and personal data are deleted.")
