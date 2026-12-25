"""What admins change is in the audit log: who, what, before and after, from where. A change
that fails leaves no entry."""

import uuid
from datetime import UTC, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminRole
from app.modules.audit.models import ActorType
from app.modules.audit.service import Actor, record
from app.modules.locations.models import Area, City
from app.modules.users.models import User
from app.modules.venues.models import VenueMember
from tests.integration.test_admin import make_admin, make_application
from tests.integration.test_claims import claim_in_review, live_venue
from tests.integration.test_leaderboards import ledger_visit
from tests.integration.test_scan_bot import add_customer
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.audit.db.helpers import CLIENT_IP, admin_id, dump, entries

pytestmark = pytest.mark.asyncio(loop_scope="session")


# --- venues ---------------------------------------------------------------------------------


async def test_pausing_a_venue(api: AsyncClient, db, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    venue, _ = await add_venue(db)
    url = f"/admin/venues/{venue.venue_code}/status"

    response = await api.patch(
        url, json={"status": "paused", "reason": "Owner on holiday"}, cookies=admin_cookies
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "venue.status_changed")
    assert (entry.actor_type, entry.actor_id) == ("admin", me)
    assert (entry.entity_type, entry.entity_id) == ("venues", venue.venue_code)
    assert entry.before == {"status": "counter_live", "status_reason": None}
    assert entry.after == {"status": "paused", "status_reason": "Owner on holiday"}
    assert str(entry.ip_address) == CLIENT_IP and entry.request_id


async def test_a_refused_change_leaves_no_entry(api: AsyncClient, db, admin_cookies) -> None:
    venue, _ = await live_venue(db, status="closed")

    response = await api.patch(
        f"/admin/venues/{venue.venue_code}/status", json={"status": "paused"}, cookies=admin_cookies
    )

    assert response.status_code == 409
    assert await entries(db, "venue.status_changed") == []


async def test_the_same_status_twice_is_one_entry(api: AsyncClient, db, admin_cookies) -> None:
    venue, _ = await add_venue(db)
    url = f"/admin/venues/{venue.venue_code}/status"

    for _ in range(2):
        await api.patch(url, json={"status": "paused"}, cookies=admin_cookies)

    assert len(await entries(db, "venue.status_changed")) == 1


async def test_moving_a_venue(api: AsyncClient, db: AsyncSession, admin_cookies) -> None:
    venue, _ = await add_venue(db)
    area = Area(city_id=venue.city_id, name="Navrangpura", slug="navrangpura")
    db.add(area)
    await db.commit()

    response = await api.patch(
        f"/admin/venues/{venue.venue_code}/location",
        json={"latitude": 23.033863, "longitude": 72.585022, "area_id": str(area.id)},
        cookies=admin_cookies,
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "venue.location_changed")
    assert entry.before == {"latitude": None, "longitude": None, "area": None}
    assert entry.after == {
        "latitude": "23.033863",
        "longitude": "72.585022",
        "area": "Navrangpura",
    }


async def test_removing_a_notch(api: AsyncClient, db, redis) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    venue, _ = await add_venue(db)
    visit = await ledger_visit(db, await add_customer(db), venue, 12, at=datetime.now(UTC))
    url = f"/admin/venues/{venue.venue_code}/notchs/{visit.notch_no}/revoke"

    for _ in range(2):  # the second time changes nothing
        await api.post(url, json={"reason": "Same code from a photo"}, cookies=reviewer)

    (entry,) = await entries(db, "visit.revoked")
    assert (entry.actor_type, entry.actor_id) == ("admin", await admin_id(api, reviewer))
    assert (entry.entity_type, entry.entity_id) == (
        "visits",
        f"{venue.venue_code}/{visit.notch_no}",
    )
    assert entry.before == {"status": "valid"}
    assert entry.after == {"status": "revoked", "revoked_reason": "Same code from a photo"}


# --- customers ------------------------------------------------------------------------------


async def test_blocking_a_customer(api: AsyncClient, db, admin_cookies) -> None:
    user = await add_customer(db)

    response = await api.patch(
        f"/admin/customers/{user.handle}/status",
        json={"status": "blocked", "reason": "Fake bills"},
        cookies=admin_cookies,
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "customer.status_changed")
    assert (entry.entity_type, entry.entity_id) == ("users", str(user.id))
    assert entry.before == {"status": "active"}
    assert entry.after == {"status": "blocked", "blocked_reason": "Fake bills"}
    assert user.phone_e164 not in dump([entry])


async def test_deleting_a_customer_keeps_only_their_id(api: AsyncClient, db, admin_cookies) -> None:
    user = await add_customer(db)
    phone, handle = user.phone_e164, user.handle

    response = await api.post(
        f"/admin/customers/{handle}/delete", json={"confirm": handle}, cookies=admin_cookies
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "customer.deleted")
    assert (entry.entity_type, entry.entity_id) == ("users", str(user.id))
    assert phone not in dump([entry]) and handle not in dump([entry])


# --- applications ---------------------------------------------------------------------------


async def city(db: AsyncSession) -> City:
    row = City(name="Ahmedabad", slug=f"ahd-{uuid.uuid4().hex[:6]}", state="Gujarat")
    db.add(row)
    await db.commit()
    return row


async def test_approving_an_application(api: AsyncClient, db, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    application = await make_application(db, await city(db))

    response = await api.post(
        f"/admin/venue-applications/{application.application_code}/approve",
        json={"latitude": 23.03, "longitude": 72.58},
        cookies=admin_cookies,
    )

    assert response.status_code == 200, response.text
    venue_code = response.json()["data"]["venue_code"]
    member = await db.scalar(select(VenueMember).where(VenueMember.email == application.email))
    rows = await entries(db)
    assert [(row.action, row.entity_type) for row in rows] == [
        ("auth.password_set", "admin_users"),  # the admin's own invite, from the fixture
        ("application.approved", "venue_applications"),
        ("venue.created", "venues"),
        ("venue_member.created", "venue_members"),
    ]
    approved, created, owner = rows[1:]
    assert {row.actor_id for row in rows[1:]} == {me}
    assert approved.entity_id == application.application_code
    assert approved.before == {"status": "pending"}
    assert approved.after == {"status": "approved", "venue": venue_code}
    assert created.entity_id == venue_code
    assert created.after["status"] == "signed" and created.after["category"] == "cafe"
    assert owner.entity_id == str(member.id)
    assert owner.after == {"role": "owner", "venue": venue_code}
    # The applicant's email, name and number stay out of the log.
    text = dump(rows)
    assert application.email not in text and "Riya" not in text and "9876543210" not in text


async def test_rejecting_an_application(api: AsyncClient, db, admin_cookies) -> None:
    application = await make_application(db, await city(db))

    response = await api.post(
        f"/admin/venue-applications/{application.application_code}/reject",
        json={"reason": "Not a café", "notify": False},
        cookies=admin_cookies,
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "application.rejected")
    assert entry.after == {
        "status": "rejected",
        "rejection_reason": "Not a café",
        "applicant_told": False,
    }


# --- claims ---------------------------------------------------------------------------------


async def test_claims_seen_approved_and_rejected(
    api: AsyncClient, db, redis, overrides, bot_under_test
) -> None:
    venue, _ = await live_venue(db)
    first = await claim_in_review(api, db, redis, bot_under_test, await add_customer(db), venue)
    second = await claim_in_review(api, db, redis, bot_under_test, await add_customer(db), venue)
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    me = await admin_id(api, reviewer)

    photo = await api.get(f"/admin/claims/{first}/photo", cookies=reviewer)
    approved = await api.post(f"/admin/claims/{first}/approve", cookies=reviewer)
    rejected = await api.post(
        f"/admin/claims/{second}/reject", json={"reason": "Bill is blurry"}, cookies=reviewer
    )

    assert (photo.status_code, approved.status_code, rejected.status_code) == (200, 200, 200)
    # The customer's own entries (claim.started, claim.photo_attached) come first.
    *_, viewed, ok = await entries(db, entity_id=first)
    *_, no = await entries(db, entity_id=second)
    assert [viewed.action, ok.action, no.action] == [
        "claim.photo_viewed",
        "claim.approved",
        "claim.rejected",
    ]
    assert {viewed.actor_id, ok.actor_id, no.actor_id} == {me}
    assert (ok.after["status"], ok.after["notch"]) == ("approved", f"{venue.venue_code}/1")
    assert ok.after["points"] > 0
    assert no.after == {
        "status": "rejected",
        "reject_code": "other",
        "reject_reason": "Bill is blurry",
    }


async def test_a_photo_that_cannot_be_shown_is_not_a_view(
    api: AsyncClient, db, admin_cookies, overrides
) -> None:
    response = await api.get("/admin/claims/CLM-AAAAAAAA/photo", cookies=admin_cookies)

    assert response.status_code == 404
    assert await entries(db, "claim.photo_viewed") == []


# --- the team ---------------------------------------------------------------------------------


async def test_inviting_and_changing_an_admin(api: AsyncClient, db, admin_cookies) -> None:
    email = f"new-{uuid.uuid4().hex[:6]}@notchs.com"

    invited = await api.post(
        "/admin/users", json={"name": "Meera", "email": email}, cookies=admin_cookies
    )
    code = invited.json()["data"]["admin_user_code"]
    their_id = invited.json()["data"]["id"]
    promoted = await api.patch(
        f"/admin/users/{code}", json={"role": "admin"}, cookies=admin_cookies
    )
    unchanged = await api.patch(
        f"/admin/users/{code}", json={"role": "admin"}, cookies=admin_cookies
    )
    link = await api.post(f"/admin/users/{code}/link", cookies=admin_cookies)

    assert [r.status_code for r in (invited, promoted, unchanged, link)] == [200, 200, 200, 200]
    rows = await entries(db, entity_id=their_id)
    assert [row.action for row in rows] == ["admin.invited", "admin.updated", "admin.link_sent"]
    # The role's name, since custom roles can't be told apart by admin/reviewer.
    assert rows[0].after == {"role": "Reviewer", "status": "invited"}
    assert (rows[1].before, rows[1].after) == ({"role": "Reviewer"}, {"role": "Admin"})
    assert email not in dump(rows) and "Meera" not in dump(rows)


async def test_tags(api: AsyncClient, db, admin_cookies) -> None:
    created = await api.post(
        "/admin/tags", json={"name": "Momos", "kind": "cuisine"}, cookies=admin_cookies
    )
    tag_id = created.json()["data"]["id"]
    renamed = await api.patch(
        f"/admin/tags/{tag_id}", json={"name": "Tibetan"}, cookies=admin_cookies
    )
    deleted = await api.delete(f"/admin/tags/{tag_id}", cookies=admin_cookies)

    assert [r.status_code for r in (created, renamed, deleted)] == [201, 200, 204]
    rows = await entries(db, entity_id=tag_id)
    assert [(row.action, row.before, row.after) for row in rows] == [
        ("tag.created", None, {"name": "Momos", "kind": "cuisine"}),
        ("tag.updated", {"name": "Momos"}, {"name": "Tibetan"}),
        ("tag.deleted", {"name": "Tibetan", "kind": "cuisine"}, None),
    ]


# --- test tools -------------------------------------------------------------------------------


async def test_logging_in_as_a_test_customer(api: AsyncClient, db, admin_cookies) -> None:
    user = await add_customer(db)

    response = await api.post(
        "/dev/login-as-customer", json={"phone": user.phone_e164}, cookies=admin_cookies
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "auth.dev_login")
    assert (entry.actor_type, entry.entity_type, entry.entity_id) == (
        "admin",
        "users",
        str(user.id),
    )


async def test_simulating_a_whatsapp_message(api: AsyncClient, db, admin_cookies) -> None:
    phone = f"+9198{uuid.uuid4().int % 10**8:08d}"

    response = await api.post(
        "/dev/simulate-inbound", json={"phone": phone, "text": "LOGIN"}, cookies=admin_cookies
    )

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "whatsapp.simulated")
    assert entry.entity_type == "whatsapp_messages"
    assert entry.entity_id == response.json()["data"]["message_id"]
    assert phone[3:] not in dump([entry])


# --- the writer -----------------------------------------------------------------------------


async def test_an_entry_goes_with_its_change(db: AsyncSession) -> None:
    """Saved in the change's own transaction: if the change rolls back, so does the entry."""
    nested = await db.begin_nested()
    await record(db, Actor(ActorType.SYSTEM, None), "test.rolled_back", "users", None)
    await nested.rollback()

    assert await entries(db, "test.rolled_back") == []


async def test_a_mistaken_phone_number_never_reaches_the_table(db: AsyncSession) -> None:
    user = await add_customer(db)

    await record(
        db,
        Actor(ActorType.SYSTEM, None),
        "test.cleaned",
        "users",
        str(user.id),
        after={"phone_e164": user.phone_e164, "status": "active"},
    )

    (entry,) = await entries(db, "test.cleaned")
    assert entry.after == {"status": "active"}
    assert isinstance(await db.get(User, user.id), User)
