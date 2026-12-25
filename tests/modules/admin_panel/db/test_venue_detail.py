"""The admin venue page (`GET /admin/venues/{code}`) and fixing a venue's details
(`PATCH /admin/venues/{code}`): everything in one place, the owner's number never in full, and
the same edit rules as the venue's own screen. Never its kind of place."""

import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminRole
from app.modules.audit.models import ActorType, AuditLog
from app.modules.locations.models import Area, City
from app.modules.users.models import User
from app.modules.venues.models import Venue
from tests.integration.test_admin import make_admin
from tests.integration.test_counter import pair, pairing_token
from tests.integration.test_leaderboards import ledger_visit
from tests.integration.test_scan_pipeline import phone

pytestmark = pytest.mark.asyncio(loop_scope="session")

OWNER_PHONE = "+919800000001"  # tests/integration/test_counter.py, `owner`


def url(owner) -> str:
    return f"/admin/venues/{owner['venue_code']}"


# --- the venue page -----------------------------------------------------------------------------


async def test_a_reviewer_sees_everything_but_the_full_number(
    api: AsyncClient, db: AsyncSession, redis, owner
) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)

    response = await api.get(url(owner), cookies=reviewer)

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["profile"]["venue_code"] == owner["venue_code"]
    assert data["profile"]["name"] == "Kahwa House"
    assert data["profile"]["category"] == "cafe"
    assert (data["total_notchs"], data["notchs_last_7_days"]) == (0, 0)
    assert (data["counter"], data["application_code"]) == (None, None)
    assert (data["tags"], data["menu_items"]) == ([], [])
    (login,) = data["logins"]
    assert login["phone_last_4"] == "0001"
    assert (login["name"], login["role"], login["status"]) == ("Riya", "owner", "active")
    assert login["password_set"] is True
    assert login["email"].endswith("@kahwa.in")
    assert OWNER_PHONE not in response.text and "9800000001" not in response.text


async def test_the_counter_phone_and_real_notchs(
    api: AsyncClient, db: AsyncSession, redis, owner, admin_cookies
) -> None:
    await pair(api, await pairing_token(api, owner))
    customer = User(phone_e164=phone())
    db.add(customer)
    await db.flush()
    venue = await db.get(Venue, owner["venue_id"])
    await ledger_visit(db, customer, venue, 10, at=datetime.now(UTC))
    await db.commit()

    data = (await api.get(url(owner), cookies=admin_cookies)).json()["data"]

    assert data["counter"]["paired"] is True
    assert data["counter"]["status"] == "active"
    assert data["counter"]["paired_at"] is not None
    assert (data["total_notchs"], data["notchs_last_7_days"]) == (1, 1)


async def test_unknown_or_badly_written_codes(api: AsyncClient, admin_cookies) -> None:
    unknown = await api.get("/admin/venues/VEN-ZZZZZZZZ", cookies=admin_cookies)
    bad = await api.get("/admin/venues/not-a-code", cookies=admin_cookies)

    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "admin.venue_not_found"
    assert bad.status_code == 422


async def test_needs_an_admin_login(api: AsyncClient, owner) -> None:
    api.cookies.clear()
    assert (await api.get(url(owner))).status_code == 401
    # A venue's own login is not an admin login.
    assert (await api.get(url(owner), cookies=owner["cookies"])).status_code == 401


# --- fixing the details -------------------------------------------------------------------------


async def test_an_admin_fixes_the_details(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    admin_id = uuid.UUID((await api.get("/admin/me", cookies=admin_cookies)).json()["data"]["id"])
    body = {"name": "Kahwa House & Co", "landmark": "Near CG Road", "category": "bar"}

    response = await api.patch(url(owner), json=body, cookies=admin_cookies)

    assert response.status_code == 200, response.text
    profile = response.json()["data"]["profile"]
    assert (profile["name"], profile["landmark"]) == ("Kahwa House & Co", "Near CG Road")
    # The kind of place never changes here (team decision, 25 Dec 2026).
    assert profile["category"] == "cafe"
    # The owner sees the fix on their own screen.
    own = await api.get("/venue/profile", cookies=owner["cookies"])
    assert own.json()["data"]["name"] == "Kahwa House & Co"
    (entry,) = await db.scalars(
        select(AuditLog)
        .where(AuditLog.action == "venue.profile_updated")
        .execution_options(populate_existing=True)
    )
    assert (entry.actor_type, entry.actor_id) == (ActorType.ADMIN, admin_id)
    assert entry.entity_id == owner["venue_code"]
    assert entry.after["changed"] == ["landmark", "name"]


async def test_an_area_of_another_city_is_refused(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    elsewhere = City(name="Surat", slug=f"srt-{uuid.uuid4().hex[:6]}", state="Gujarat")
    db.add(elsewhere)
    await db.flush()
    area = Area(city_id=elsewhere.id, name="Adajan", slug="adajan")
    db.add(area)
    await db.commit()

    response = await api.patch(url(owner), json={"area_id": str(area.id)}, cookies=admin_cookies)

    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "venues.location_invalid"


async def test_reviewers_cannot_change_anything(
    api: AsyncClient, db: AsyncSession, redis, owner
) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)

    response = await api.patch(url(owner), json={"name": "Not Allowed"}, cookies=reviewer)

    assert response.status_code == 403
    assert (await db.get(Venue, owner["venue_id"], populate_existing=True)).name == "Kahwa House"


async def test_fixing_an_unknown_venue(api: AsyncClient, admin_cookies) -> None:
    response = await api.patch(
        "/admin/venues/VEN-ZZZZZZZZ", json={"name": "Nobody"}, cookies=admin_cookies
    )

    assert response.status_code == 404
