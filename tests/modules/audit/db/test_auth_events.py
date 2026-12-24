"""Logins, failed logins, passwords and sessions in the audit log (admins and venue owners share
the code). Failed attempts stay recorded although their request fails."""

import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminUser
from app.modules.audit.models import ActorType
from app.modules.auth.enums import AccountStatus
from app.modules.auth.models import AuthToken
from app.modules.auth.tokens import hash_token
from app.modules.venues.models import VenueMember
from tests.integration.test_admin import ADMIN_PASSWORD, cookie, make_admin
from tests.modules.audit.db.helpers import CLIENT_IP, admin_id, dump, entries

pytestmark = pytest.mark.asyncio(loop_scope="session")

OWNER_PASSWORD = "owner pass 1984"  # tests/integration/test_counter.py


async def admin_email(api: AsyncClient, cookies: dict[str, str]) -> str:
    return (await api.get("/admin/me", cookies=cookies)).json()["data"]["email"]


async def login(api: AsyncClient, email: str, password: str, who: str = "admin"):
    response = await api.post(f"/{who}/auth/login", json={"email": email, "password": password})
    api.cookies.clear()
    return response


# --- admins ---------------------------------------------------------------------------------


async def test_first_password_from_the_invite(api: AsyncClient, db, redis) -> None:
    cookies = await make_admin(db, redis, api)
    me = await admin_id(api, cookies)

    (entry,) = await entries(db, "auth.password_set", entity_id=str(me))

    assert (entry.actor_type, entry.actor_id, entry.entity_type) == ("admin", me, "admin_users")
    assert entry.after == {"via": "invite", "status": "active"}
    assert str(entry.ip_address) == CLIENT_IP and entry.request_id


async def test_login_and_wrong_password(api: AsyncClient, db, redis, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    email = await admin_email(api, admin_cookies)

    good = await login(api, email, ADMIN_PASSWORD)
    bad = await login(api, email, "not the password 1")

    assert (good.status_code, bad.status_code) == (200, 401)
    (ok,) = await entries(db, "auth.login", entity_id=str(me))
    assert (ok.actor_type, ok.actor_id) == ("admin", me)
    (failed,) = await entries(db, "auth.login_failed", entity_id=str(me))
    # Whoever typed it isn't known: a visitor, trying this account.
    assert (failed.actor_type, failed.actor_id) == ("public", None)
    assert failed.after == {"reason": "wrong_password"}
    assert str(failed.ip_address) == CLIENT_IP


async def test_unknown_email_keeps_nothing_about_it(api: AsyncClient, db) -> None:
    email = f"nobody-{uuid.uuid4().hex[:6]}@notchs.com"

    response = await login(api, email, "whatever password 1")

    assert response.status_code == 401
    (entry,) = await entries(db, "auth.login_failed")
    assert (entry.entity_type, entry.entity_id) == ("admin_users", None)
    assert entry.after == {"reason": "unknown_account"}
    assert email not in dump([entry])


async def test_a_locked_out_email_stops_adding_entries(api: AsyncClient, db, admin_cookies) -> None:
    email = await admin_email(api, admin_cookies)

    for _ in range(8):
        await login(api, email, "not the password 1")

    # 5 wrong tries lock the email from this address; the rest add nothing.
    assert len(await entries(db, "auth.login_failed")) == 5


async def test_a_switched_off_admin_who_knows_the_password(
    api: AsyncClient, db: AsyncSession, admin_cookies
) -> None:
    me = await admin_id(api, admin_cookies)
    email = await admin_email(api, admin_cookies)
    await db.execute(
        update(AdminUser).where(AdminUser.id == me).values(status=AccountStatus.DISABLED)
    )
    await db.commit()

    response = await login(api, email, ADMIN_PASSWORD)

    assert response.status_code == 403
    (entry,) = await entries(db, "auth.login_failed", entity_id=str(me))
    assert entry.after == {"reason": "account_inactive"}


async def test_forgot_password_only_for_real_accounts(api: AsyncClient, db, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    email = await admin_email(api, admin_cookies)

    for address in (email, f"nobody-{uuid.uuid4().hex[:6]}@notchs.com"):
        response = await api.post(
            "/admin/auth/forgot-password", json={"email": address, "turnstile_token": "ok"}
        )
        assert response.status_code == 202

    (entry,) = await entries(db, "auth.password_reset_requested")
    assert (entry.actor_type, entry.entity_id) == ("public", str(me))


async def test_change_password_and_a_wrong_current_one(api: AsyncClient, db, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    url = "/admin/auth/change-password"

    wrong = await api.post(
        url,
        json={"current_password": "not it at all 1", "new_password": "a new password 2027"},
        cookies=admin_cookies,
    )
    right = await api.post(
        url,
        json={"current_password": ADMIN_PASSWORD, "new_password": "a new password 2027"},
        cookies=admin_cookies,
    )
    api.cookies.clear()

    assert (wrong.status_code, right.status_code) == (400, 200)
    (failed,) = await entries(db, "auth.reauth_failed")
    (changed,) = await entries(db, "auth.password_changed")
    for entry in (failed, changed):
        assert (entry.actor_type, entry.actor_id, entry.entity_id) == ("admin", me, str(me))
    assert "a new password" not in dump([failed, changed])


async def test_logout(api: AsyncClient, db, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    logged_in = await login(api, await admin_email(api, admin_cookies), ADMIN_PASSWORD)

    response = await api.post(
        "/auth/admin/logout", cookies={"nx_admin_rt": cookie(logged_in, "nx_admin_rt")}
    )

    assert response.status_code == 204
    (entry,) = await entries(db, "auth.logout")
    assert (entry.actor_type, entry.actor_id, entry.entity_id) == ("admin", me, str(me))


async def test_logout_without_a_session_records_nothing(api: AsyncClient, db) -> None:
    response = await api.post("/auth/admin/logout", cookies={"nx_admin_rt": "not-a-token"})

    assert response.status_code == 204
    assert await entries(db, "auth.logout") == []


async def test_a_stolen_session_reused(api: AsyncClient, db: AsyncSession, admin_cookies) -> None:
    me = await admin_id(api, admin_cookies)
    logged_in = await login(api, await admin_email(api, admin_cookies), ADMIN_PASSWORD)
    old = cookie(logged_in, "nx_admin_rt")
    assert (await api.post("/auth/admin/refresh", cookies={"nx_admin_rt": old})).status_code == 200
    api.cookies.clear()
    await db.execute(
        update(AuthToken)
        .where(AuthToken.token_hash == hash_token(old))
        .values(used_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await db.commit()

    replay = await api.post("/auth/admin/refresh", cookies={"nx_admin_rt": old})

    assert replay.status_code == 401
    (entry,) = await entries(db, "auth.session_reuse_detected")
    assert (entry.actor_type, entry.entity_type, entry.entity_id) == (
        "public",
        "admin_users",
        str(me),
    )
    assert str(entry.ip_address) == CLIENT_IP
    # The ordinary refresh before it added nothing: only the invite, the login and this.
    assert [row.action for row in await entries(db)] == [
        "auth.password_set",
        "auth.login",
        "auth.session_reuse_detected",
    ]


# --- venue owners -----------------------------------------------------------------------------


async def test_venue_owner_login_and_email_change(
    api: AsyncClient, db: AsyncSession, outbox, owner
) -> None:
    member = await db.scalar(select(VenueMember).where(VenueMember.venue_id == owner["venue_id"]))
    new_email = f"new-{uuid.uuid4().hex[:6]}@kahwa.in"

    logged_in = await login(api, member.email, OWNER_PASSWORD, who="venue")
    sent = await api.post(
        "/venue/me/email/send-code",
        json={"new_email": new_email, "current_password": OWNER_PASSWORD},
        cookies=owner["cookies"],
    )
    code = re.search(r"\b\d{6}\b", outbox.sent[-1].text)[0]
    verified = await api.post(
        "/venue/me/email/verify", json={"code": code}, cookies=owner["cookies"]
    )

    assert (logged_in.status_code, sent.status_code, verified.status_code) == (200, 202, 200)
    rows = await entries(db, entity_id=str(member.id))
    assert [row.action for row in rows] == [
        "auth.password_set",
        "auth.login",
        "auth.email_change_requested",
        "auth.email_changed",
    ]
    assert {(row.actor_type, row.actor_id, row.entity_type) for row in rows} == {
        (ActorType.VENUE_MEMBER, member.id, "venue_members")
    }
    assert rows[2].after == {"result": "code_sent"}
    # Neither address is kept.
    assert new_email not in dump(rows) and "kahwa.in" not in dump(rows)
