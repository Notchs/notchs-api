"""Team roles (team decision, 25 Dec 2026).

    Roles editor (System management, Admin role only)
        permissions       the module list the grid is drawn from (permissions.py)
        list / get        each role with its ticks and how many people have it
        set ticks         the role's full list of ticks; Admin is locked

    Script only (python -m app.cli): roles are never made, renamed or removed on a screen
        create, rename, delete

Admin (`is_owner`) always has every permission. Reviewer is built in too: its ticks can change,
but not its name, because the API's `role: "reviewer"` points to it (roles.py). A role someone
still has can't be deleted. Every change is in the audit log.
"""

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.modules.admin_users.exceptions import (
    AdminPermissionUnknownException,
    AdminRoleBuiltInException,
    AdminRoleInUseException,
    AdminRoleLockedException,
    AdminRoleNameInvalidException,
    AdminRoleNameTakenException,
    AdminRoleNotFoundException,
)
from app.modules.admin_users.models import (
    REVIEWER_ROLE_NAME,
    AdminRoleDefinition,
    AdminRolePermission,
    AdminUser,
)
from app.modules.admin_users.permissions import ALL, MODULES, with_view
from app.modules.admin_users.schemas import (
    AdminRoleOut,
    PermissionActionOut,
    PermissionModuleOut,
)
from app.modules.audit.service import Actor, record

logger = get_logger(__name__)

# The grid's order: modules as listed, then view, create, edit, delete.
_ORDER = {
    f"{module.value}.{action.value}": (m, a)
    for m, (module, info) in enumerate(MODULES.items())
    for a, action in enumerate(info.actions)
}


def ordered(keys: Iterable[str]) -> list[str]:
    return sorted(keys, key=lambda k: _ORDER.get(k, (len(_ORDER), 0)))


def permission_modules() -> list[PermissionModuleOut]:
    return [
        PermissionModuleOut(
            module=module.value,
            label=info.label,
            actions=[
                PermissionActionOut(action=action, description=description)
                for action, description in info.actions.items()
            ],
        )
        for module, info in MODULES.items()
    ]


def _is_reviewer(role: AdminRoleDefinition) -> bool:
    return not role.is_owner and role.name.lower() == REVIEWER_ROLE_NAME.lower()


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not 2 <= len(name) <= 40:
        raise AdminRoleNameInvalidException()
    return name


class RoleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # --- Roles editor ---------------------------------------------------------------------

    async def list(self) -> list[AdminRoleOut]:
        roles = (
            await self.session.scalars(
                select(AdminRoleDefinition).order_by(
                    AdminRoleDefinition.is_owner.desc(), func.lower(AdminRoleDefinition.name)
                )
            )
        ).all()
        counts = dict(
            (
                await self.session.execute(
                    select(AdminUser.role_id, func.count()).group_by(AdminUser.role_id)
                )
            ).all()
        )
        return [self._out(role, counts.get(role.id, 0)) for role in roles]

    async def get(self, code: str) -> AdminRoleOut:
        role = await self._by_code(code)
        return self._out(role, await self._member_count(role))

    async def set_permissions(self, code: str, keys: list[str], *, who: Actor) -> AdminRoleOut:
        role = await self._by_code(code, lock=True)
        if role.is_owner:
            raise AdminRoleLockedException()
        if not set(keys) <= ALL:
            raise AdminPermissionUnknownException()
        before = role.permissions
        after = with_view(keys)
        # Remove and add only the differences: rows are (role, permission), so re-adding a
        # kept tick would clash with itself.
        role.permission_rows = [row for row in role.permission_rows if row.permission in after] + [
            AdminRolePermission(permission=k) for k in after - before
        ]
        await self.session.flush()
        if after != before:
            await record(
                self.session,
                who,
                "admin_role.permissions_changed",
                "admin_roles",
                str(role.id),
                before={"permissions": ordered(before)},
                after={"permissions": ordered(after)},
            )
        logger.info("Role %s now has %d permissions", role.admin_role_code, len(after))
        return self._out(role, await self._member_count(role))

    async def by_code(self, code: str) -> AdminRoleDefinition:
        """A role for the Team page (giving someone a role)."""
        return await self._by_code(code)

    # --- script only (python -m app.cli) --------------------------------------------------

    async def create(self, name: str, description: str | None, *, who: Actor) -> AdminRoleOut:
        """A new role with no ticks: an Admin ticks what it may do in the Roles editor."""
        name = _clean_name(name)
        await self._name_free(name)
        role = AdminRoleDefinition(
            name=name, description=(description or "").strip()[:200] or None, permission_rows=[]
        )
        self.session.add(role)
        await self.session.flush()
        await record(
            self.session,
            who,
            "admin_role.created",
            "admin_roles",
            str(role.id),
            after={"name": name},
        )
        logger.info("Role %s created", role.admin_role_code)
        return self._out(role, 0)

    async def rename(self, name: str, new_name: str, *, who: Actor) -> AdminRoleOut:
        role = await self._editable(name)
        new_name = _clean_name(new_name)
        if new_name.lower() != role.name.lower():
            await self._name_free(new_name)
        old = role.name
        role.name = new_name
        await self.session.flush()
        await record(
            self.session,
            who,
            "admin_role.renamed",
            "admin_roles",
            str(role.id),
            before={"name": old},
            after={"name": new_name},
        )
        logger.info("Role %s renamed", role.admin_role_code)
        return self._out(role, await self._member_count(role))

    async def delete(self, name: str, *, who: Actor) -> None:
        role = await self._editable(name)
        if await self._member_count(role):
            raise AdminRoleInUseException()
        await record(
            self.session,
            who,
            "admin_role.deleted",
            "admin_roles",
            str(role.id),
            before={"name": role.name, "permissions": ordered(role.permissions)},
        )
        await self.session.delete(role)
        await self.session.flush()
        logger.info("Role %s deleted", role.admin_role_code)

    # --- helpers --------------------------------------------------------------------------

    async def _by_code(self, code: str, *, lock: bool = False) -> AdminRoleDefinition:
        query = select(AdminRoleDefinition).where(AdminRoleDefinition.admin_role_code == code)
        if lock:
            query = query.with_for_update()
        role = await self.session.scalar(query)
        if role is None:
            raise AdminRoleNotFoundException()
        return role

    async def _editable(self, name: str) -> AdminRoleDefinition:
        """A role the script may rename or delete: found by name, never Admin or Reviewer."""
        role = await self.session.scalar(
            select(AdminRoleDefinition)
            .where(func.lower(AdminRoleDefinition.name) == " ".join(name.split()).lower())
            .with_for_update()
        )
        if role is None:
            raise AdminRoleNotFoundException()
        if role.is_owner or _is_reviewer(role):
            raise AdminRoleBuiltInException()
        return role

    async def _name_free(self, name: str) -> None:
        taken = await self.session.scalar(
            select(AdminRoleDefinition.id).where(
                func.lower(AdminRoleDefinition.name) == name.lower()
            )
        )
        if taken is not None:
            raise AdminRoleNameTakenException()

    async def _member_count(self, role: AdminRoleDefinition) -> int:
        return (
            await self.session.scalar(
                select(func.count()).select_from(AdminUser).where(AdminUser.role_id == role.id)
            )
            or 0
        )

    @staticmethod
    def _out(role: AdminRoleDefinition, member_count: int) -> AdminRoleOut:
        return AdminRoleOut(
            admin_role_code=role.admin_role_code,
            name=role.name,
            description=role.description,
            is_locked=role.is_owner,
            member_count=member_count,
            permissions=ordered(role.permissions),
        )
