"""Helping a venue's owner get in, from the admin venue page: a new link, fixing a wrong email,
logging them out everywhere and lifting the wrong-password lock. Admins only, all audited, and
no email address ever in the audit log."""

import json

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.admin_users.models import AdminRole
from app.modules.audit.models import ActorType, AuditLog
from app.modules.auth.enums import AccountStatus
from app.modules.auth.password_auth import MAX_LOGIN_FAILURES
from app.modules.venues.models import VenueMember
from tests.integration.test_admin import make_admin, token_from

pytestmark = pytest.mark.asyncio(loop_scope="session")

PASSWORD = "owner pass 1984"  # tests/integration/test_counter.py, `owner`
NEW_PASSWORD = "a brand new pass 2027"


def url(owner, action: str) -> str:
    return f"/admin/venues/{owner['venue_code']}/owner/{action}"


async def the_owner(db: AsyncSession, owner) -> VenueMember:
    member = await db.scalar(
        select(VenueMember)
        .where(VenueMember.venue_id == owner["venue_id"])
        .execution_options(populate_existing=True)
    )
    assert member is not None
    return member


async def login(api: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    response = await api.post("/venue/auth/login", json={"email": email, "password": password})
    api.cookies.clear()
    return response


async def set_password(api: AsyncClient, text: str, password: str = NEW_PASSWORD) -> Response:
    token = token_from(text, settings.VENUE_APP_URL)
    response = await api.post(
        "/venue/auth/set-password", json={"token": token, "password": password}
    )
    api.cookies.clear()
    return response


async def entries(db: AsyncSession, action: str) -> list[AuditLog]:
    return list(
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.action == action)
            .order_by(AuditLog.id)
            .execution_options(populate_existing=True)
        )
    )


# --- a new link ---------------------------------------------------------------------------------


async def test_a_new_link_for_an_owner_who_forgot(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies, outbox
) -> None:
    member = await the_owner(db, owner)
    member_id, email = member.id, member.email

    response = await api.post(url(owner, "send-link"), cookies=admin_cookies)

    assert response.status_code == 200, response.text
    (message,) = outbox.sent
    assert message.to == email
    assert (await set_password(api, message.text)).status_code == 200
    assert (await login(api, email, NEW_PASSWORD)).status_code == 200
    (entry,) = await entries(db, "venue_member.link_sent")
    assert entry.actor_type == ActorType.ADMIN
    assert (entry.entity_type, entry.entity_id) == ("venue_members", str(member_id))
    assert entry.after == {"link": "reset"}


async def test_the_welcome_email_again_before_a_password_is_set(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies, outbox
) -> None:
    member = await the_owner(db, owner)
    member.status, member.password_hash = AccountStatus.INVITED, None
    await db.commit()

    response = await api.post(url(owner, "send-link"), cookies=admin_cookies)

    assert response.status_code == 200, response.text
    (message,) = outbox.sent
    assert "Kahwa House" in message.text  # the welcome email names the place
    assert (await set_password(api, message.text)).status_code == 200
    (entry,) = await entries(db, "venue_member.link_sent")
    assert entry.after == {"link": "welcome"}


async def test_no_link_for_a_login_that_is_turned_off(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies, outbox
) -> None:
    member = await the_owner(db, owner)
    member.status = AccountStatus.DISABLED
    await db.commit()

    response = await api.post(url(owner, "send-link"), cookies=admin_cookies)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "admin.venue_login_disabled"
    assert outbox.sent == []


# --- fixing a wrong email -----------------------------------------------------------------------


async def test_fixing_the_email_starts_again_from_a_link(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies, outbox
) -> None:
    member = await the_owner(db, owner)
    old_email = member.email
    new_email = "riya.kahwa@example.in"
    before = await login(api, old_email)
    assert before.status_code == 200

    response = await api.put(
        url(owner, "email"), json={"email": "  Riya.Kahwa@Example.in "}, cookies=admin_cookies
    )

    assert response.status_code == 200, response.text
    member = await the_owner(db, owner)
    assert (member.email, member.status, member.password_hash) == (
        new_email,
        AccountStatus.INVITED,
        None,
    )
    # Whoever had the old address can't get in any more: no password, no session.
    assert (await login(api, old_email)).status_code == 401
    assert (await login(api, new_email)).status_code == 401
    # The login is no longer active: its last access cookie is refused too.
    assert (await api.get("/venue/profile", cookies=owner["cookies"])).status_code == 403
    # Only the new address hears from us, and its link works.
    (message,) = outbox.sent
    assert message.to == new_email
    assert (await set_password(api, message.text)).status_code == 200
    assert (await login(api, new_email, NEW_PASSWORD)).status_code == 200
    (changed,) = await entries(db, "venue_member.email_changed")
    assert changed.after == {"login_reset": True}
    text = json.dumps([changed.before, changed.after])
    assert "@" not in text


@pytest.mark.parametrize(
    ("email", "status", "code"),
    [
        ("taken", 409, "auth.email_taken"),
        ("same", 422, "auth.email_unchanged"),
        ("not-an-email", 422, None),
    ],
)
async def test_emails_that_cannot_be_used(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies, outbox, email, status, code
) -> None:
    member = await the_owner(db, owner)
    if email == "taken":
        other = VenueMember(
            venue_id=owner["venue_id"],
            phone_e164="+919800000002",
            name="Someone",
            email="taken@kahwa.in",
            role="manager",
        )
        db.add(other)
        await db.commit()
        email = other.email
    elif email == "same":
        email = member.email

    response = await api.put(url(owner, "email"), json={"email": email}, cookies=admin_cookies)

    assert response.status_code == status, response.text
    if code:
        assert response.json()["error"]["code"] == code
    assert outbox.sent == []


# --- logging out everywhere ---------------------------------------------------------------------


async def test_signing_the_owner_out_everywhere(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    member = await the_owner(db, owner)
    member_id = member.id
    logged_in = await login(api, member.email)
    refresh_cookie = logged_in.cookies.get("nx_venue_rt")
    assert refresh_cookie

    response = await api.post(url(owner, "sign-out"), cookies=admin_cookies)

    assert response.status_code == 200, response.text
    again = await api.post("/auth/venue/refresh", cookies={"nx_venue_rt": refresh_cookie})
    assert again.status_code == 401
    (entry,) = await entries(db, "venue_member.signed_out")
    assert entry.entity_id == str(member_id)


# --- lifting the wrong-password lock ------------------------------------------------------------


async def test_unblocking_after_too_many_wrong_passwords(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    email = (await the_owner(db, owner)).email
    for _ in range(MAX_LOGIN_FAILURES):
        await login(api, email, "wrong password 123")
    assert (await login(api, email)).status_code == 401  # locked, even with the right one

    first = await api.post(url(owner, "unblock"), cookies=admin_cookies)
    second = await api.post(url(owner, "unblock"), cookies=admin_cookies)

    assert first.json()["data"] == {"was_blocked": True}
    assert second.json()["data"] == {"was_blocked": False}
    assert (await login(api, email)).status_code == 200
    first_entry, second_entry = await entries(db, "venue_member.unblocked")
    assert (first_entry.after, second_entry.after) == (
        {"was_blocked": True},
        {"was_blocked": False},
    )


# --- who may -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "action", "body"),
    [
        ("post", "send-link", None),
        ("put", "email", {"email": "new@kahwa.in"}),
        ("post", "sign-out", None),
        ("post", "unblock", None),
    ],
)
async def test_reviewers_cannot_help(
    api: AsyncClient, db: AsyncSession, redis, owner, outbox, method, action, body
) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)

    response = await api.request(method, url(owner, action), json=body, cookies=reviewer)

    assert response.status_code == 403
    assert outbox.sent == []


async def test_an_unknown_venue(api: AsyncClient, admin_cookies) -> None:
    response = await api.post("/admin/venues/VEN-ZZZZZZZZ/owner/send-link", cookies=admin_cookies)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "admin.venue_not_found"
