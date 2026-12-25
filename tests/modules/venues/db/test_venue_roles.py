"""Venue roles on a real database: the Admin role ticks what every venue owner may do, each venue
endpoint checks its tick, and Account always works."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminRole
from app.modules.audit.models import AuditLog
from app.modules.venues.permissions import VENUE_ALL, venue_ordered
from tests.integration.test_admin import make_admin

pytestmark = pytest.mark.asyncio(loop_scope="session")

OWNER = "/admin/venue-roles/owner/permissions"


async def save(api: AsyncClient, cookies, permissions: list[str]):
    response = await api.put(OWNER, json={"permissions": permissions}, cookies=cookies)
    api.cookies.clear()
    return response


async def test_the_venue_grid_comes_from_the_module_list(api: AsyncClient, admin_cookies) -> None:
    response = await api.get("/admin/venue-permissions", cookies=admin_cookies)

    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    ticks = {
        f"{r['module']}.{a['action']}" for r in rows if not r["always_on"] for a in r["actions"]
    }
    assert ticks == VENUE_ALL
    (account,) = [r for r in rows if r["always_on"]]
    assert account["module"] == "account"
    counter = next(r for r in rows if r["module"] == "counter_phone")
    assert [a["action"] for a in counter["actions"]] == ["view", "create", "edit", "delete"]


async def test_owners_start_with_everything(api: AsyncClient, admin_cookies, owner) -> None:
    roles = (await api.get("/admin/venue-roles", cookies=admin_cookies)).json()["data"]
    api.cookies.clear()
    me = (await api.get("/venue/me", cookies=owner["cookies"])).json()["data"]

    (role,) = roles
    assert (role["role"], role["name"]) == ("owner", "Venue owner")
    assert role["permissions"] == venue_ordered(VENUE_ALL)
    assert role["member_count"] >= 1
    assert me["permissions"] == venue_ordered(VENUE_ALL)


async def test_an_unticked_action_is_refused_from_the_next_click(
    api: AsyncClient, db: AsyncSession, admin_cookies, owner
) -> None:
    keep = sorted(VENUE_ALL - {"counter_phone.delete"})

    saved = await save(api, admin_cookies, keep)

    assert saved.status_code == 200, saved.text
    assert "counter_phone.delete" not in saved.json()["data"]["permissions"]
    removed = await api.delete("/venue/counter", cookies=owner["cookies"])
    # Everything else still works.
    seen = await api.get("/venue/profile", cookies=owner["cookies"])
    me = (await api.get("/venue/me", cookies=owner["cookies"])).json()["data"]
    assert removed.status_code == 403
    assert removed.json()["error"]["code"] == "venue.permission_denied"
    assert seen.status_code == 200
    assert "counter_phone.delete" not in me["permissions"]

    (entry,) = list(
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.action == "venue_role.permissions_changed")
            .execution_options(populate_existing=True)
        )
    )
    assert (entry.entity_type, entry.entity_id) == ("venue_roles", "owner")
    assert entry.before == {"permissions": venue_ordered(VENUE_ALL)}
    assert entry.after == {"permissions": venue_ordered(keep)}


async def test_ticks_bring_their_view_and_account_always_works(
    api: AsyncClient, admin_cookies, owner
) -> None:
    nothing = await save(api, admin_cookies, [])
    me = await api.get("/venue/me", cookies=owner["cookies"])
    profile = await api.get("/venue/profile", cookies=owner["cookies"])

    assert nothing.json()["data"]["permissions"] == []
    assert me.status_code == 200
    assert me.json()["data"]["permissions"] == []
    assert profile.status_code == 403

    edit_only = await save(api, admin_cookies, ["profile.edit"])
    assert edit_only.json()["data"]["permissions"] == ["profile.view", "profile.edit"]
    assert (await api.get("/venue/profile", cookies=owner["cookies"])).status_code == 200


async def test_unknown_ticks_roles_and_who_may_save(
    api: AsyncClient, db: AsyncSession, redis, admin_cookies
) -> None:
    unknown = await api.put(
        OWNER, json={"permissions": ["counter_phone.fly"]}, cookies=admin_cookies
    )
    manager = await api.put(
        "/admin/venue-roles/manager/permissions", json={"permissions": []}, cookies=admin_cookies
    )
    api.cookies.clear()
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    api.cookies.clear()
    refused = await api.put(OWNER, json={"permissions": []}, cookies=reviewer)

    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "venue_roles.permission_unknown"
    # Managers come in Phase 2.
    assert manager.status_code == 404
    assert manager.json()["error"]["code"] == "venue_roles.not_found"
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "auth.admin_role_required"
