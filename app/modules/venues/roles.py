"""Venue roles (team decision, 25 Dec 2026): what each kind of venue login may do on the venue site,
the same for every venue. Only the Notchs team's Admin role changes the ticks, in the Roles editor
(admin_users/roles_router.py). Today there is one role, the owner; managers come in Phase 2 and
are not offered until then.

Every venue endpoint checks its tick (`venue_allow`, auth/dependencies.py); `GET /venue/me` sends
the ticks so the venue site can hide what isn't allowed. Account (login, password, email) is
never a tick. Every change is in the audit log.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.modules.admin_users.schemas import PermissionActionOut, PermissionModuleOut
from app.modules.audit.service import Actor, record
from app.modules.auth.enums import AccountStatus
from app.modules.venues.exceptions import (
    VenuePermissionUnknownException,
    VenueRoleNotFoundException,
)
from app.modules.venues.models import VenueMember, VenueMemberRole, VenueRolePermission
from app.modules.venues.permissions import (
    ALWAYS_ON,
    VENUE_ALL,
    VENUE_MODULES,
    venue_known,
    venue_ordered,
    venue_with_view,
)
from app.modules.venues.schemas import VenueRoleOut

logger = get_logger(__name__)

# The roles the editor offers, with their names. Manager joins in Phase 2.
OFFERED = {VenueMemberRole.OWNER: "Venue owner"}


def venue_permission_modules() -> list[PermissionModuleOut]:
    """The venue grid's rows, then Account (always on)."""
    rows = [(module.value, info, False) for module, info in VENUE_MODULES.items()]
    rows += [(module, info, True) for module, info in ALWAYS_ON.items()]
    return [
        PermissionModuleOut(
            module=module,
            label=info.label,
            actions=[
                PermissionActionOut(action=action, description=description)
                for action, description in info.actions.items()
            ],
            always_on=always_on,
        )
        for module, info, always_on in rows
    ]


async def role_permissions(session: AsyncSession, role: str) -> frozenset[str]:
    """The ticks of a venue role, still in the list. One small query by primary key."""
    rows = await session.scalars(
        select(VenueRolePermission.permission).where(VenueRolePermission.role == role)
    )
    return venue_known(rows)


class VenueRoleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self) -> list[VenueRoleOut]:
        return [await self._out(role) for role in OFFERED]

    async def set_permissions(self, role: str, keys: list[str], *, who: Actor) -> VenueRoleOut:
        offered = self._offered(role)
        if not set(keys) <= VENUE_ALL:
            raise VenuePermissionUnknownException()
        # One editor at a time: lock this role's rows (there may be none).
        rows = (
            await self.session.scalars(
                select(VenueRolePermission)
                .where(VenueRolePermission.role == offered)
                .with_for_update()
            )
        ).all()
        before = venue_known(row.permission for row in rows)
        after = venue_with_view(keys)
        for row in rows:
            if row.permission not in after:
                await self.session.delete(row)
        self.session.add_all(
            VenueRolePermission(role=offered.value, permission=k) for k in after - before
        )
        await self.session.flush()
        if after != before:
            await record(
                self.session,
                who,
                "venue_role.permissions_changed",
                "venue_roles",
                offered.value,
                before={"permissions": venue_ordered(before)},
                after={"permissions": venue_ordered(after)},
            )
        logger.info("Venue role %s now has %d permissions", offered.value, len(after))
        return await self._out(offered)

    @staticmethod
    def _offered(role: str) -> VenueMemberRole:
        try:
            offered = VenueMemberRole(role)
        except ValueError:
            raise VenueRoleNotFoundException() from None
        if offered not in OFFERED:
            raise VenueRoleNotFoundException()
        return offered

    async def _out(self, role: VenueMemberRole) -> VenueRoleOut:
        members = await self.session.scalar(
            select(func.count())
            .select_from(VenueMember)
            .where(VenueMember.role == role, VenueMember.status != AccountStatus.DISABLED)
        )
        return VenueRoleOut(
            role=role.value,
            name=OFFERED[role],
            member_count=members or 0,
            permissions=venue_ordered(await role_permissions(self.session, role.value)),
        )
