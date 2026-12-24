"""What customers do is in the audit log: joining on WhatsApp, login links, their profile,
phone change, deleting their account, claims and invites. Plus admins made from the command line
or the settings. IDs only: never a number, a name or a code."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.admin_users.bootstrap import ensure_first_admin
from app.modules.audit.models import ActorType
from app.modules.auth.customer_auth import MAX_LINKS_PER_WINDOW
from app.modules.users.models import User, UserStatus
from app.modules.whatsapp.bot import CONSENT_BUTTON
from tests.integration.test_claims import live_venue, send_photo, start
from tests.integration.test_customer_auth import consume, link_for, token_of
from tests.integration.test_first_admin import EMAIL, founder, no_admins
from tests.integration.test_leaderboards import logged_in
from tests.integration.test_phone_change import code_for
from tests.integration.test_scan_bot import add_customer, receive
from tests.integration.test_scan_pipeline import phone
from tests.modules.audit.db.helpers import CLIENT_IP, dump, entries

pytestmark = pytest.mark.asyncio(loop_scope="session")


# --- joining ------------------------------------------------------------------------------------


async def test_joining_on_whatsapp_and_agreeing(db: AsyncSession, bot_under_test) -> None:
    number = phone()

    await receive(db, bot_under_test, number, "Hi")
    await receive(db, bot_under_test, number, "Hi again")  # the same customer: no new entry
    await receive(db, bot_under_test, number, CONSENT_BUTTON.title, button_id=CONSENT_BUTTON.id)

    user = await db.scalar(select(User).where(User.phone_e164 == number))
    (created,) = await entries(db, "customer.created")
    assert (created.actor_type, created.actor_id) == (ActorType.USER, user.id)
    assert (created.entity_type, created.entity_id) == ("users", str(user.id))
    assert created.after == {"via": "whatsapp"}
    (agreed,) = await entries(db, "customer.consent_given")
    assert agreed.after["purpose"] == "privacy_notice"
    # From WhatsApp, not a web request: no address.
    assert created.ip_address is None
    assert number[-6:] not in dump(await entries(db))


# --- logging in ---------------------------------------------------------------------------------


async def test_a_link_sent_and_used(api: AsyncClient, db: AsyncSession, redis) -> None:
    user = await add_customer(db)
    user_id = user.id

    token = token_of(await link_for(db, redis, user))
    response = await consume(api, token)

    assert response.status_code == 200, response.text
    (sent,) = await entries(db, "auth.login_link_sent")
    (login,) = await entries(db, "auth.login")
    assert (sent.actor_type, sent.actor_id, sent.entity_id) == (
        ActorType.USER,
        user_id,
        str(user_id),
    )
    assert (login.actor_type, login.actor_id, login.entity_id) == (
        ActorType.USER,
        user_id,
        str(user_id),
    )
    assert str(login.ip_address) == CLIENT_IP
    assert token not in dump(await entries(db))


async def test_a_bad_link_is_kept_though_the_request_fails(api: AsyncClient, db) -> None:
    response = await consume(api, "not-a-real-token-but-long-enough")

    assert response.status_code >= 400
    (failed,) = await entries(db, "auth.login_failed")
    assert (failed.actor_type, failed.actor_id) == (ActorType.PUBLIC, None)
    assert (failed.entity_type, failed.entity_id) == ("users", None)
    assert failed.after == {"reason": "invalid_link"}
    assert str(failed.ip_address) == CLIENT_IP


async def test_a_blocked_customers_link(api: AsyncClient, db: AsyncSession, redis) -> None:
    user = await add_customer(db)
    user_id = user.id
    token = token_of(await link_for(db, redis, user))
    user.status = UserStatus.BLOCKED
    user.blocked_reason = "Fake bills (test)"
    await db.commit()

    response = await consume(api, token)

    assert response.status_code >= 400
    (failed,) = await entries(db, "auth.login_failed")
    assert failed.entity_id == str(user_id)
    assert failed.after == {"reason": "account_inactive"}


async def test_too_many_links(db: AsyncSession, redis, bot_under_test) -> None:
    user = await add_customer(db)
    user_id = user.id

    for _ in range(MAX_LINKS_PER_WINDOW + 1):
        await receive(db, bot_under_test, user.phone_e164, "LOGIN")

    assert len(await entries(db, "auth.login_link_sent")) == MAX_LINKS_PER_WINDOW
    (refused,) = await entries(db, "auth.login_link_refused")
    assert (refused.actor_id, refused.after) == (user_id, {"reason": "rate_limited"})


# --- the profile --------------------------------------------------------------------------------


async def test_profile_changes_name_the_fields_only(
    api: AsyncClient, db: AsyncSession, redis
) -> None:
    user = await add_customer(db)
    user_id = user.id
    cookies = await logged_in(api, db, redis, user)
    body = {"name": "Zoravar Test", "theme": "dark", "instagram_handle": "zoravar.test"}

    first = await api.patch("/me", json=body, cookies=cookies)
    again = await api.patch("/me", json=body, cookies=cookies)
    shown = await api.patch("/me", json={"show_instagram_to_venues": True}, cookies=cookies)

    assert (first.status_code, again.status_code, shown.status_code) == (200, 200, 200)
    first_entry, shown_entry = await entries(db, "customer.profile_updated")  # none for "again"
    assert (first_entry.actor_type, first_entry.actor_id) == (ActorType.USER, user_id)
    assert first_entry.after == {"changed": ["name", "theme", "instagram"]}
    assert first_entry.before is None
    assert shown_entry.after == {
        "changed": ["show_instagram_to_venues"],
        "show_instagram_to_venues": True,
    }
    assert "Zoravar" not in dump([first_entry]) and "zoravar" not in dump([first_entry])
    assert str(first_entry.ip_address) == CLIENT_IP


async def test_leaderboard_visibility(api: AsyncClient, db: AsyncSession, redis) -> None:
    user = await add_customer(db)
    cookies = await logged_in(api, db, redis, user)

    for _ in range(2):  # the same choice again adds nothing
        response = await api.patch("/leaderboards/me", json={"is_public": True}, cookies=cookies)
        assert response.status_code == 200, response.text

    (entry,) = await entries(db, "customer.leaderboard_visibility_changed")
    assert (entry.before, entry.after) == ({"is_public": False}, {"is_public": True})


async def test_removing_a_picture_that_isnt_there_records_nothing(
    api: AsyncClient, db: AsyncSession, redis
) -> None:
    user = await add_customer(db)
    cookies = await logged_in(api, db, redis, user)

    response = await api.delete("/me/photo", cookies=cookies)

    assert response.status_code == 200, response.text
    assert await entries(db, "customer.photo_changed") == []


# --- phone change -------------------------------------------------------------------------------


async def test_phone_change_keeps_no_numbers_or_codes(
    api: AsyncClient, db: AsyncSession, redis, bot_under_test
) -> None:
    user = await add_customer(db)
    user_id, old_number, new_number = user.id, user.phone_e164, phone()
    cookies = await logged_in(api, db, redis, user)

    command = await code_for(api, cookies)  # "CHANGE 123456"
    await receive(db, bot_under_test, new_number, command)

    (started,) = await entries(db, "customer.phone_change_started")
    (changed,) = await entries(db, "customer.phone_changed")
    assert (started.actor_id, changed.actor_id) == (user_id, user_id)
    assert changed.entity_id == str(user_id)
    text = dump(await entries(db))
    assert old_number[-6:] not in text and new_number[-6:] not in text
    assert command.split()[1] not in text


async def test_a_taken_number_is_refused(
    api: AsyncClient, db: AsyncSession, redis, bot_under_test
) -> None:
    user = await add_customer(db)
    other = await add_customer(db)
    cookies = await logged_in(api, db, redis, user)

    await receive(db, bot_under_test, other.phone_e164, await code_for(api, cookies))

    (refused,) = await entries(db, "customer.phone_change_refused")
    assert refused.after == {"reason": "number_taken"}
    assert await entries(db, "customer.phone_changed") == []


# --- deleting the account -----------------------------------------------------------------------


async def test_deleting_my_account(api: AsyncClient, db: AsyncSession, redis) -> None:
    user = await add_customer(db)
    user_id = user.id
    cookies = await logged_in(api, db, redis, user)

    response = await api.post("/me/delete", json={"confirm": "DELETE"}, cookies=cookies)

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "customer.deleted")
    assert (entry.actor_type, entry.actor_id) == (ActorType.USER, user_id)
    assert (entry.entity_id, entry.after) == (str(user_id), {"by": "self"})


# --- claims and invites -------------------------------------------------------------------------


async def test_a_claim_started_and_its_photo(
    api: AsyncClient, db: AsyncSession, redis, bot_under_test, overrides
) -> None:
    venue, _ = await live_venue(db)
    venue_code = venue.venue_code
    user = await add_customer(db)
    user_id = user.id
    cookies = await logged_in(api, db, redis, user)

    code = (await start(api, cookies, venue_code)).json()["data"]["claim_code"]
    await receive(db, bot_under_test, user.phone_e164, f"CLAIM {code}")
    await send_photo(db, bot_under_test, user.phone_e164)

    (started,) = await entries(db, "claim.started")
    (photo,) = await entries(db, "claim.photo_attached")
    assert (started.actor_id, started.entity_type, started.entity_id) == (
        user_id,
        "visit_claims",
        code,
    )
    assert started.after == {"venue": venue_code}
    assert (photo.actor_type, photo.actor_id, photo.entity_id) == (ActorType.USER, user_id, code)
    assert (photo.before, photo.after) == ({"status": "awaiting_photo"}, {"status": "in_review"})


async def test_adding_who_invited_me(api: AsyncClient, db: AsyncSession, redis) -> None:
    inviter = await add_customer(db)
    user = await add_customer(db)
    inviter_id, user_id, handle = inviter.id, user.id, inviter.handle
    cookies = await logged_in(api, db, redis, user)

    response = await api.post("/me/referral/inviter", json={"invite_code": handle}, cookies=cookies)

    assert response.status_code == 200, response.text
    (entry,) = await entries(db, "referral.inviter_added")
    assert (entry.actor_id, entry.entity_id) == (user_id, str(user_id))
    assert entry.after == {"inviter": str(inviter_id)}


# --- admins made outside the panel --------------------------------------------------------------


async def test_the_admin_made_from_settings(db: AsyncSession, redis, outbox, monkeypatch) -> None:
    monkeypatch.setattr(settings, "FIRST_ADMIN_EMAIL", EMAIL)
    monkeypatch.setattr(settings, "FIRST_ADMIN_NAME", "Founder Test")
    monkeypatch.setattr(settings, "FIRST_ADMIN_PASSWORD", None)
    await no_admins(db)

    assert await ensure_first_admin(db, redis, outbox) is True

    admin = await founder(db)
    (entry,) = await entries(db, "admin.created")
    assert (entry.actor_type, entry.actor_id) == (ActorType.SYSTEM, None)
    assert (entry.entity_type, entry.entity_id) == ("admin_users", str(admin.id))
    assert entry.after == {"via": "settings", "role": "admin", "status": "invited"}
    assert "founder" not in dump([entry]).lower()
