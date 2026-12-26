"""Team roles on a real database: the Roles editor (Admin role only), each endpoint's tick, the
Team page giving any role, and the roles script (create, rename, delete)."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cli import CLI
from app.core.config import settings
from app.modules.admin_users.exceptions import (
    AdminRoleBuiltInException,
    AdminRoleInUseException,
    AdminRoleNameTakenException,
)
from app.modules.admin_users.models import AdminRole, AdminRoleDefinition, AdminUser
from app.modules.admin_users.permissions import ALL
from app.modules.admin_users.role_service import RoleService
from app.modules.audit.models import AuditLog
from app.modules.auth.admin_auth import AdminAuthService
from tests.integration.test_admin import ADMIN_PASSWORD, cookie, make_admin, token_from

pytestmark = pytest.mark.asyncio(loop_scope="session")

REVIEWER_TICKS = [
    "dashboard.view",
    "venue_applications.view",
    "venues.view",
    "notchs.view",
    "notchs.delete",
    "customers.view",
    "claims.view",
    "claims.edit",
    "rewards.view",
    "rewards.edit",
    "tags.view",
]


def name() -> str:
    return f"Test role {uuid.uuid4().hex[:6]}"


async def new_role(db: AsyncSession) -> AdminRoleDefinition:
    out = await RoleService(db).create(name(), "Made by a test", who=CLI)
    await db.commit()
    role = await db.scalar(
        select(AdminRoleDefinition).where(
            AdminRoleDefinition.admin_role_code == out.admin_role_code
        )
    )
    assert role is not None
    return role


async def login_with(
    db: AsyncSession, redis, api: AsyncClient, role: AdminRoleDefinition
) -> dict[str, str]:
    """Someone on the team with this role, logged in. Returns their access cookie."""
    person = AdminUser(name="Priya", email=f"p-{uuid.uuid4().hex[:6]}@notchs.com", role=role)
    db.add(person)
    await db.flush()
    invite = await AdminAuthService(db, redis).invite_email(person)
    await db.commit()
    response = await api.post(
        "/admin/auth/set-password",
        json={"token": token_from(invite.text, settings.ADMIN_APP_URL), "password": ADMIN_PASSWORD},
    )
    assert response.status_code == 200, response.text
    api.cookies.clear()
    return {"nx_admin_at": cookie(response, "nx_admin_at")}


async def entries(db: AsyncSession, action: str) -> list[AuditLog]:
    return list(
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.action == action)
            .order_by(AuditLog.id)
            .execution_options(populate_existing=True)
        )
    )


# --- the Roles editor -----------------------------------------------------------------------------


async def test_the_grid_comes_from_the_module_list(api: AsyncClient, admin_cookies) -> None:
    response = await api.get("/admin/permissions", cookies=admin_cookies)

    assert response.status_code == 200, response.text
    modules = response.json()["data"]
    keys = {f"{m['module']}.{a['action']}" for m in modules for a in m["actions"]}
    assert keys == ALL
    venues = next(m for m in modules if m["module"] == "venues")
    assert venues["label"] == "Venues"
    assert [a["action"] for a in venues["actions"]] == ["view", "edit"]
    assert all(a["description"] for m in modules for a in m["actions"])


async def test_admin_is_locked_and_reviewer_keeps_what_it_could_do(
    api: AsyncClient, admin_cookies
) -> None:
    roles = (await api.get("/admin/roles", cookies=admin_cookies)).json()["data"]

    admin, *others = roles
    assert (admin["name"], admin["is_locked"]) == ("Admin", True)
    assert set(admin["permissions"]) == ALL
    assert admin["member_count"] >= 1
    reviewer = next(r for r in others if r["name"] == "Reviewer")
    assert reviewer["is_locked"] is False
    assert reviewer["permissions"] == REVIEWER_TICKS

    locked = await api.put(
        f"/admin/roles/{admin['admin_role_code']}/permissions",
        json={"permissions": []},
        cookies=admin_cookies,
    )
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "admin_roles.locked"


async def test_saving_ticks_adds_view_and_is_audited(
    api: AsyncClient, db: AsyncSession, admin_cookies
) -> None:
    role = await new_role(db)
    code, role_id = role.admin_role_code, str(role.id)

    response = await api.put(
        f"/admin/roles/{code}/permissions",
        json={"permissions": ["customers.edit", "tags.delete", "tags.view"]},
        cookies=admin_cookies,
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["permissions"] == [
        "customers.view",
        "customers.edit",
        "tags.view",
        "tags.delete",
    ]
    assert data["member_count"] == 0
    (entry,) = await entries(db, "admin_role.permissions_changed")
    assert entry.entity_id == role_id
    assert entry.before == {"permissions": []}
    assert entry.after == {"permissions": data["permissions"]}

    # Saving again with fewer ticks removes the rest.
    fewer = await api.put(
        f"/admin/roles/{code}/permissions",
        json={"permissions": ["tags.view"]},
        cookies=admin_cookies,
    )
    assert fewer.json()["data"]["permissions"] == ["tags.view"]
    one = await api.get(f"/admin/roles/{code}", cookies=admin_cookies)
    assert one.json()["data"]["permissions"] == ["tags.view"]


async def test_unknown_ticks_and_unknown_roles(
    api: AsyncClient, db: AsyncSession, admin_cookies
) -> None:
    role = await new_role(db)

    unknown = await api.put(
        f"/admin/roles/{role.admin_role_code}/permissions",
        json={"permissions": ["venues.fly"]},
        cookies=admin_cookies,
    )
    missing = await api.get("/admin/roles/ROL-ZZZZZZZZ", cookies=admin_cookies)
    bad = await api.get("/admin/roles/not-a-code", cookies=admin_cookies)

    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "admin_roles.permission_unknown"
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "admin_roles.not_found"
    assert bad.status_code == 422


async def test_only_the_admin_role_opens_system_management(
    api: AsyncClient, db: AsyncSession, redis
) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    api.cookies.clear()

    for method, path in [
        ("GET", "/admin/permissions"),
        ("GET", "/admin/roles"),
        ("PUT", "/admin/roles/ROL-ZZZZZZZZ/permissions"),
        ("GET", "/admin/users"),
        ("GET", "/admin/system"),
    ]:
        response = await api.request(method, path, cookies=reviewer, json={"permissions": []})
        assert response.status_code == 403, (method, path)
        assert response.json()["error"]["code"] == "auth.admin_role_required"


# --- each endpoint checks its tick ----------------------------------------------------------------


async def test_a_tick_works_from_the_next_click(
    api: AsyncClient, db: AsyncSession, redis, admin_cookies
) -> None:
    role = await new_role(db)
    role_code, role_name = role.admin_role_code, role.name
    priya = await login_with(db, redis, api, role)

    before = await api.get("/admin/customers", cookies=priya)
    me = (await api.get("/admin/me", cookies=priya)).json()["data"]
    assert before.status_code == 403
    assert before.json()["error"]["code"] == "admin.permission_denied"
    assert (me["role"], me["role_name"], me["permissions"]) == ("reviewer", role_name, [])

    await api.put(
        f"/admin/roles/{role_code}/permissions",
        json={"permissions": ["customers.view"]},
        cookies=admin_cookies,
    )
    api.cookies.clear()

    after = await api.get("/admin/customers", cookies=priya)
    me = (await api.get("/admin/me", cookies=priya)).json()["data"]
    assert after.status_code == 200, after.text
    assert me["permissions"] == ["customers.view"]
    # Seeing is not changing.
    block = await api.patch(
        "/admin/customers/nobody.here/status", json={"status": "active"}, cookies=priya
    )
    assert block.status_code == 403
    assert block.json()["error"]["code"] == "admin.permission_denied"


async def test_the_audit_log_is_its_own_tick(
    api: AsyncClient, db: AsyncSession, redis, admin_cookies
) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    api.cookies.clear()

    refused = await api.get("/admin/audit-logs", cookies=reviewer)
    allowed = await api.get("/admin/audit-logs", cookies=admin_cookies)

    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "admin.permission_denied"
    assert allowed.status_code == 200


async def test_admin_me_lists_everything_for_the_admin_role(
    api: AsyncClient, admin_cookies
) -> None:
    me = (await api.get("/admin/me", cookies=admin_cookies)).json()["data"]

    assert (me["role"], me["role_name"]) == ("admin", "Admin")
    assert me["role_code"].startswith("ROL-")
    assert set(me["permissions"]) == ALL


# --- the Team page gives any role -----------------------------------------------------------------


async def test_the_team_page_gives_any_role(
    api: AsyncClient, db: AsyncSession, admin_cookies
) -> None:
    role = await new_role(db)
    role_code, role_name = role.admin_role_code, role.name

    invited = await api.post(
        "/admin/users",
        json={
            "name": "Meera",
            "email": f"m-{uuid.uuid4().hex[:6]}@notchs.com",
            "role_code": role_code,
        },
        cookies=admin_cookies,
    )
    assert invited.status_code == 200, invited.text
    person = invited.json()["data"]
    assert (person["role_code"], person["role_name"], person["role"]) == (
        role_code,
        role_name,
        "reviewer",
    )

    moved = await api.patch(
        f"/admin/users/{person['admin_user_code']}",
        json={"role": "reviewer"},
        cookies=admin_cookies,
    )
    assert moved.json()["data"]["role_name"] == "Reviewer"
    unknown = await api.patch(
        f"/admin/users/{person['admin_user_code']}",
        json={"role_code": "ROL-ZZZZZZZZ"},
        cookies=admin_cookies,
    )
    assert unknown.status_code == 404
    (entry,) = [
        e
        for e in await entries(db, "admin.updated")
        if e.after == {"role": "Reviewer"} and e.before == {"role": role_name}
    ]
    assert entry.entity_type == "admin_users"


# --- the roles script -----------------------------------------------------------------------------


async def test_the_script_makes_renames_and_deletes_roles(db: AsyncSession) -> None:
    roles = RoleService(db)
    first, second = name(), name()

    made = await roles.create(first, None, who=CLI)
    assert (made.permissions, made.is_locked, made.member_count) == ([], False, 0)
    with pytest.raises(AdminRoleNameTakenException):
        await roles.create(first.upper(), None, who=CLI)
    renamed = await roles.rename(first, second, who=CLI)
    assert renamed.name == second
    await roles.delete(second, who=CLI)
    await db.commit()

    gone = AdminRoleDefinition.admin_role_code == made.admin_role_code
    assert await db.scalar(select(AdminRoleDefinition).where(gone)) is None
    assert [e.after for e in await entries(db, "admin_role.created")][-1] == {"name": first}
    assert [e.after for e in await entries(db, "admin_role.renamed")][-1] == {"name": second}
    assert (await entries(db, "admin_role.deleted"))[-1].actor_type == "system"


async def test_the_script_keeps_built_in_and_used_roles(
    api: AsyncClient, db: AsyncSession, redis
) -> None:
    roles = RoleService(db)
    role = await new_role(db)
    role_name = role.name
    await login_with(db, redis, api, role)

    for built_in in ("Admin", "reviewer"):
        with pytest.raises(AdminRoleBuiltInException):
            await roles.rename(built_in, name(), who=CLI)
        with pytest.raises(AdminRoleBuiltInException):
            await roles.delete(built_in, who=CLI)
    with pytest.raises(AdminRoleInUseException):
        await roles.delete(role_name, who=CLI)
