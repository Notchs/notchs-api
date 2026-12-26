"""The Roles editor (profile menu > System management > Roles editor). Admin role only.

    GET /admin/permissions                  the modules and their actions: the grid's rows
    GET /admin/roles                        every role, its ticks and how many people have it
    GET /admin/roles/{ROL-code}             one role
    PUT /admin/roles/{ROL-code}/permissions save a role's ticks

    GET /admin/venue-permissions                  the venue site's modules: the venue grid
    GET /admin/venue-roles                        venue roles (today: Venue owner) and their ticks
    PUT /admin/venue-roles/{role}/permissions     save a venue role's ticks (every venue at once)

Team roles are made, renamed and deleted only with the script (`python -m app.cli create-role`,
`rename-role`, `delete-role`): there is no endpoint for it (team decision, 25 Dec 2026).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from app.common.dependencies import DBSession
from app.common.schemas import CustomResponse
from app.modules.admin_users.role_service import RoleService, permission_modules
from app.modules.admin_users.schemas import AdminRoleOut, PermissionModuleOut, RolePermissionsIn
from app.modules.audit.models import ActorType
from app.modules.audit.service import actor
from app.modules.auth.dependencies import CurrentFullAdmin
from app.modules.venues.roles import VenueRoleService, venue_permission_modules
from app.modules.venues.schemas import VenueRoleOut

router = APIRouter(prefix="/admin", tags=["Admin: roles"])

RoleCode = Annotated[str, Path(pattern=r"^ROL-[0-9A-Z]{8}$")]


def get_role_service(session: DBSession) -> RoleService:
    return RoleService(session)


RolesDep = Annotated[RoleService, Depends(get_role_service)]


@router.get(
    "/permissions",
    response_model=CustomResponse[list[PermissionModuleOut]],
    summary="The modules and their actions (view, create, edit, delete): the Roles editor grid",
)
async def permissions(_: CurrentFullAdmin) -> CustomResponse[list[PermissionModuleOut]]:
    return CustomResponse(message="OK", data=permission_modules())


@router.get(
    "/roles",
    response_model=CustomResponse[list[AdminRoleOut]],
    summary="Every role with its ticks, Admin first",
)
async def list_roles(_: CurrentFullAdmin, roles: RolesDep) -> CustomResponse[list[AdminRoleOut]]:
    return CustomResponse(message="OK", data=await roles.list())


@router.get("/roles/{role_code}", response_model=CustomResponse[AdminRoleOut], summary="One role")
async def get_role(
    role_code: RoleCode, _: CurrentFullAdmin, roles: RolesDep
) -> CustomResponse[AdminRoleOut]:
    return CustomResponse(message="OK", data=await roles.get(role_code))


@router.put(
    "/roles/{role_code}/permissions",
    response_model=CustomResponse[AdminRoleOut],
    summary="Save a role's ticks (the full list); works from each person's next click",
)
async def set_role_permissions(
    role_code: RoleCode,
    body: RolePermissionsIn,
    request: Request,
    admin: CurrentFullAdmin,
    roles: RolesDep,
) -> CustomResponse[AdminRoleOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    role = await roles.set_permissions(role_code, body.permissions, who=who)
    return CustomResponse(message="Saved.", data=role)


# --- venue roles (venues/roles.py): the same editor, the "Venue" group ------------------------


def get_venue_role_service(session: DBSession) -> VenueRoleService:
    return VenueRoleService(session)


VenueRolesDep = Annotated[VenueRoleService, Depends(get_venue_role_service)]


@router.get(
    "/venue-permissions",
    response_model=CustomResponse[list[PermissionModuleOut]],
    summary="The venue site's modules and their actions: the Roles editor grid for venue roles",
)
async def venue_permissions(_: CurrentFullAdmin) -> CustomResponse[list[PermissionModuleOut]]:
    return CustomResponse(message="OK", data=venue_permission_modules())


@router.get(
    "/venue-roles",
    response_model=CustomResponse[list[VenueRoleOut]],
    summary="Venue roles (today: Venue owner) with their ticks",
)
async def list_venue_roles(
    _: CurrentFullAdmin, roles: VenueRolesDep
) -> CustomResponse[list[VenueRoleOut]]:
    return CustomResponse(message="OK", data=await roles.list())


@router.put(
    "/venue-roles/{role}/permissions",
    response_model=CustomResponse[VenueRoleOut],
    summary="Save a venue role's ticks (the full list): changes every venue from its next click",
)
async def set_venue_role_permissions(
    role: Annotated[str, Path(pattern=r"^[a-z]{3,20}$")],
    body: RolePermissionsIn,
    request: Request,
    admin: CurrentFullAdmin,
    roles: VenueRolesDep,
) -> CustomResponse[VenueRoleOut]:
    who = actor(request, ActorType.ADMIN, admin.id)
    saved = await roles.set_permissions(role, body.permissions, who=who)
    return CustomResponse(message="Saved.", data=saved)
