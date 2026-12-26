"""The team's admin accounts and roles, as the Admin role sees them in System management."""

import uuid
from datetime import datetime

from pydantic import Field

from app.common.schemas import BaseSchema, PublicCode
from app.modules.admin_users.models import AdminRole
from app.modules.admin_users.permissions import Action
from app.modules.auth.emails import Email
from app.modules.auth.enums import AccountStatus


class AdminUserOut(BaseSchema):
    id: uuid.UUID
    admin_user_code: PublicCode
    name: str
    email: str
    # `admin` for the Admin role, `reviewer` for any other role: see role_name.
    role: AdminRole
    role_code: PublicCode
    role_name: str
    # invited (link not used yet), active or disabled.
    status: AccountStatus
    # Kept for the panel: false only when disabled.
    is_active: bool
    # Whether they have set a password yet (a new admin hasn't until they open their link).
    has_password: bool
    last_login_at: datetime | None
    created_at: datetime


class AdminUserIn(BaseSchema):
    name: str = Field(min_length=2, max_length=60)
    email: Email
    # Any role, by its ROL- code (GET /admin/roles). Without it, `role` picks Admin or Reviewer.
    role_code: PublicCode | None = None
    role: AdminRole = AdminRole.REVIEWER


class AdminUserUpdate(BaseSchema):
    # Any role, by its ROL- code; `role` (admin or reviewer) still works.
    role_code: PublicCode | None = None
    role: AdminRole | None = None
    is_active: bool | None = None


class PermissionActionOut(BaseSchema):
    action: Action
    # What the tick allows, for the grid's tooltip.
    description: str


class PermissionModuleOut(BaseSchema):
    """One row of the Roles editor grid. Actions not listed don't exist for the module."""

    module: str
    label: str
    actions: list[PermissionActionOut]
    # Shown ticked and greyed out, never saved: e.g. a venue's Account (login, password).
    always_on: bool = False


class AdminRoleOut(BaseSchema):
    admin_role_code: PublicCode
    name: str
    description: str | None
    # The Admin role: every permission, its ticks can't be changed.
    is_locked: bool
    # Accounts with this role, turned-off ones included.
    member_count: int
    # "module.action" keys, e.g. "venues.edit". Every key for the Admin role.
    permissions: list[str]


class RolePermissionsIn(BaseSchema):
    """The role's ticks after saving: the full list, not a change. Create, edit or delete on a
    module also ticks its view."""

    permissions: list[str] = Field(max_length=200)
