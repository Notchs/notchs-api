"""A venue's scan attempts for the team (`GET /admin/venues/{code}/scans`) and the 7-day scan counts
on the venue list, on a real database. Customers appear by @handle, never by phone number."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminRole
from app.modules.scans.models import ScanSession
from app.modules.venues.models import Venue
from tests.integration.test_admin import make_admin
from tests.integration.test_scan_bot import add_customer, store
from tests.integration.test_venue_insights import refused, visit

pytestmark = pytest.mark.asyncio(loop_scope="session")


def url(owner, query: str = "") -> str:
    return f"/admin/venues/{owner['venue_code']}/scans{query}"


def ago(**delta: float) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


async def test_a_reviewer_sees_the_same_totals_as_the_venue_with_handles(
    api: AsyncClient, db: AsyncSession, redis, owner
) -> None:
    venue = await db.get(Venue, owner["venue_id"])
    guest, stranger = await add_customer(db), await add_customer(db)
    guest_handle, guest_phone = guest.handle, guest.phone_e164
    stranger_handle, stranger_phone = stranger.handle, stranger.phone_e164
    row = await visit(db, guest, venue, ago(minutes=30))
    notch_number = row.notch_no
    await refused(db, guest, venue, "already_today")
    await refused(db, stranger, venue, "expired_code")
    await refused(db, stranger, venue, "expired_code")
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)

    response = await api.get(url(owner), cookies=reviewer)
    own = await api.get("/venue/insights/scans", cookies=owner["cookies"])

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["venue_code"], data["range"]) == (owner["venue_code"], "7d")
    assert data["scan_totals"] == own.json()["data"]["scan_totals"]
    assert data["scan_totals"]["total_scans"] == 4
    assert data["scan_totals"]["refused"] == {"already_today": 1, "expired_code": 2}
    seen = sorted(
        (s["scan_result"], s["customer_handle"], s["notch_number"]) for s in data["scans"]
    )
    assert seen == sorted(
        [
            ("verified", guest_handle, notch_number),
            ("already_today", guest_handle, None),
            ("expired_code", stranger_handle, None),
            ("expired_code", stranger_handle, None),
        ]
    )
    assert "guest_number" not in data["scans"][0]
    for number in (guest_phone, stranger_phone):
        assert number not in response.text and number[3:] not in response.text


async def test_only_this_venue_and_only_the_range(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    venue = await db.get(Venue, owner["venue_id"])
    customer = await add_customer(db)
    await refused(db, customer, venue, "wrong_code")
    message = await store(db, customer.phone_e164, "x")
    # Ten days ago: in the 30-day view, not the 7-day one.
    db.add(
        ScanSession(
            user_id=customer.id,
            venue_id=venue.id,
            inbound_message_id=message.id,
            status="rejected",
            reject_reason="code_used",
            created_at=ago(days=10),
        )
    )
    # A scan that matched no venue is not this venue's.
    message = await store(db, customer.phone_e164, "y")
    db.add(
        ScanSession(
            user_id=customer.id,
            inbound_message_id=message.id,
            status="rejected",
            reject_reason="unknown_venue",
        )
    )
    await db.commit()

    week = (await api.get(url(owner), cookies=admin_cookies)).json()["data"]
    month = (await api.get(url(owner, "?range=30d"), cookies=admin_cookies)).json()["data"]

    assert week["scan_totals"]["refused"] == {"wrong_code": 1}
    assert month["range"] == "30d"
    assert month["scan_totals"]["refused"] == {"wrong_code": 1, "code_used": 1}


async def test_a_deleted_customer_shows_no_handle(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    venue = await db.get(Venue, owner["venue_id"])
    customer = await add_customer(db)
    handle = customer.handle
    await refused(db, customer, venue, "wrong_code")
    customer.deleted_at = datetime.now(UTC)
    await db.commit()

    response = await api.get(url(owner), cookies=admin_cookies)

    (scan,) = response.json()["data"]["scans"]
    assert scan["customer_handle"] is None
    assert handle not in response.text


async def test_unknown_codes_bad_ranges_and_logins(api: AsyncClient, owner, admin_cookies) -> None:
    unknown = await api.get("/admin/venues/VEN-ZZZZZZZZ/scans", cookies=admin_cookies)
    bad_range = await api.get(url(owner, "?range=90d"), cookies=admin_cookies)
    api.cookies.clear()
    no_login = await api.get(url(owner))
    # A venue's own login is not an admin login.
    venue_login = await api.get(url(owner), cookies=owner["cookies"])

    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "admin.venue_not_found"
    assert bad_range.status_code == 422
    assert venue_login.status_code == 401
    assert no_login.status_code == 401


async def test_the_venue_list_counts_scans_this_week(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    venue = await db.get(Venue, owner["venue_id"])
    customer = await add_customer(db)
    await visit(db, customer, venue, ago(minutes=5))
    await refused(db, customer, venue, "already_today")
    await refused(db, customer, venue, "daily_limit")
    message = await store(db, customer.phone_e164, "x")
    db.add(
        ScanSession(
            user_id=customer.id,
            venue_id=venue.id,
            inbound_message_id=message.id,
            status="rejected",
            reject_reason="wrong_code",
            created_at=ago(days=20),
        )
    )
    await db.commit()

    response = await api.get(
        "/admin/venues", params={"q": owner["venue_code"]}, cookies=admin_cookies
    )

    (row,) = response.json()["data"]["items"]
    assert (row["scans_last_7_days"], row["refused_scans_last_7_days"]) == (3, 2)
