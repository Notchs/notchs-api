"""The Roles editor (profile menu > System management > Roles editor). Admin role only.

    GET /admin/permissions                  the modules and their actions: the grid's rows
    GET /admin/roles                        every role, its ticks and how many people have it
    GET /admin/roles/{ROL-code}             one role
    PUT /admin/roles/{ROL-code}/permissions save a role's ticks

Roles are made, renamed and deleted only with the script (`python -m app.cli create-role`,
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
