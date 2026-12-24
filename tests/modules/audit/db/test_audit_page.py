"""`GET /admin/audit-logs`: admins only, newest first, filters, and people shown by their code or
handle, never by an internal id."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminRole
from app.modules.audit.models import ActorType, AuditLog
from tests.integration.test_admin import make_admin
from tests.integration.test_leaderboards import ledger_visit
from tests.integration.test_scan_bot import add_customer
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.audit.db.helpers import admin_id

pytestmark = pytest.mark.asyncio(loop_scope="session")

URL = "/admin/audit-logs"


async def page(api: AsyncClient, cookies: dict[str, str], **params: object) -> dict:
    response = await api.get(URL, params=params, cookies=cookies)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_admins_only(api: AsyncClient, db, redis) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    api.cookies.clear()  # the client keeps the cookie from setting the password

    assert (await api.get(URL)).status_code == 401
    assert (await api.get(URL, cookies=reviewer)).status_code == 403


async def test_newest_first_with_people_by_code(api: AsyncClient, db, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    code = (await api.get("/admin/me", cookies=admin_cookies)).json()["data"]["admin_user_code"]
    venue, _ = await add_venue(db, name="Chai Point")
    await api.patch(
        f"/admin/venues/{venue.venue_code}/status", json={"status": "paused"}, cookies=admin_cookies
    )

    response = await api.get(URL, cookies=admin_cookies)
    data = response.json()["data"]

    assert [item["action"] for item in data["items"]] == [
        "venue.status_changed",
        "auth.password_set",
    ]
    paused, invited = data["items"]
    assert paused["actor"] == {"type": "admin", "ref": code, "name": "Abhishek"}
    assert (paused["entity_type"], paused["entity_ref"]) == ("venues", venue.venue_code)
    assert paused["after"]["status"] == "paused"
    assert paused["ip_address"] == "203.0.113.7" and paused["request_id"]
    # The admin's own account is shown by its code.
    assert (invited["entity_type"], invited["entity_ref"]) == ("admin_users", code)
    assert str(me) not in response.text


async def test_filters(api: AsyncClient, db, admin_cookies, owner) -> None:
    code = (await api.get("/admin/me", cookies=admin_cookies)).json()["data"]["admin_user_code"]
    venue, _ = await add_venue(db, name="Chai Point")
    user = await add_customer(db)
    visit = await ledger_visit(db, user, venue, 12, at=datetime.now(UTC))
    await api.patch(
        f"/admin/venues/{venue.venue_code}/status", json={"status": "paused"}, cookies=admin_cookies
    )
    await api.post(
        f"/admin/venues/{venue.venue_code}/notchs/{visit.notch_no}/revoke",
        json={"reason": "Same code twice"},
        cookies=admin_cookies,
    )
    await api.patch(
        f"/admin/customers/{user.handle}/status", json={"status": "blocked"}, cookies=admin_cookies
    )

    def actions(data: dict) -> list[str]:
        return [item["action"] for item in data["items"]]

    assert actions(await page(api, admin_cookies, action="visit.revoked")) == ["visit.revoked"]
    assert actions(await page(api, admin_cookies, action="auth.")) == [
        "auth.password_set",  # the admin's invite
        "auth.password_set",  # the venue owner's first password
    ]
    assert actions(await page(api, admin_cookies, actor=code)) == [
        "customer.status_changed",
        "visit.revoked",
        "venue.status_changed",
        "auth.password_set",
    ]
    # A venue as "who": its owner's own actions.
    owned = await page(api, admin_cookies, actor=owner["venue_code"])
    assert actions(owned) == ["auth.password_set"]
    assert owned["items"][0]["actor"] == {
        "type": "venue_member",
        "ref": owner["venue_code"],
        "name": "Kahwa House",
    }
    assert owned["items"][0]["entity_ref"] == owner["venue_code"]
    # A venue as "what": the venue and its Notchs.
    assert actions(await page(api, admin_cookies, about=venue.venue_code)) == [
        "visit.revoked",
        "venue.status_changed",
    ]
    # A customer, by handle, with or without the @.
    for ref in (user.handle, f"@{user.handle}"):
        about = await page(api, admin_cookies, about=ref)
        assert actions(about) == ["customer.status_changed"]
        assert about["items"][0]["entity_ref"] == f"@{user.handle}"
    assert actions(await page(api, admin_cookies, actor_type=ActorType.VENUE_MEMBER)) == [
        "auth.password_set"
    ]
    # Unknown people find nothing.
    assert (await page(api, admin_cookies, actor="ADM-AAAAAAAA"))["total"] == 0
    assert (await page(api, admin_cookies, about="@nobody.here"))["total"] == 0


async def test_the_last_30_days_unless_asked(
    api: AsyncClient, db: AsyncSession, admin_cookies
) -> None:
    long_ago = datetime.now(UTC) - timedelta(days=40)
    db.add(
        AuditLog(
            created_at=long_ago,
            actor_type=ActorType.SYSTEM,
            action="test.old",
            entity_type="venues",
            entity_id="VEN-AAAAAAAA",
        )
    )
    await db.commit()

    recent = await page(api, admin_cookies, action="test.old")
    asked = await page(
        api,
        admin_cookies,
        action="test.old",
        since=(long_ago - timedelta(days=1)).isoformat(),
        until=(long_ago + timedelta(days=1)).isoformat(),
    )

    assert recent["total"] == 0
    assert asked["total"] == 1
    assert asked["items"][0]["actor"] == {"type": "system", "ref": None, "name": None}


@pytest.mark.parametrize(
    "params",
    [
        {"since": "2026-12-20T00:00:00Z", "until": "2026-12-10T00:00:00Z"},  # backwards
        {"since": "2025-01-01T00:00:00Z", "until": "2026-12-10T00:00:00Z"},  # over a year
        {"actor": "riya k"},  # neither a code nor a handle
        {"about": "VEN-AB12"},
        {"action": "Auth.Login"},
    ],
)
async def test_bad_filters(api: AsyncClient, admin_cookies, params) -> None:
    response = await api.get(URL, params=params, cookies=admin_cookies)

    assert response.status_code == 422


async def test_pages(api: AsyncClient, db, admin_cookies) -> None:
    venue, _ = await add_venue(db)
    url = f"/admin/venues/{venue.venue_code}/status"
    for status in ("paused", "counter_live", "paused"):
        await api.patch(url, json={"status": status}, cookies=admin_cookies)

    first = await page(api, admin_cookies, action="venue.status_changed", size=2)
    second = await page(api, admin_cookies, action="venue.status_changed", size=2, page=2)

    assert (first["total"], first["pages"], len(first["items"]), len(second["items"])) == (
        3,
        2,
        2,
        1,
    )
    assert [item["after"]["status"] for item in first["items"] + second["items"]] == [
        "paused",
        "counter_live",
        "paused",
    ]
