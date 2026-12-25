"""Automatic logout (team decision, 25 Dec 2026): each kind of login ends after its idle time
with no use, and in any case its longest time after logging in. A refresh after that is
`auth.session_expired`, recorded once in the audit log."""

from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminUser
from app.modules.audit.models import ActorType, AuditLog
from app.modules.auth.enums import RevokeReason, SubjectType
from app.modules.auth.models import AuthToken
from app.modules.auth.sessions import Subject, session_limits
from app.modules.users.models import User
from app.modules.venues.models import VenueMember
from tests.integration.test_sessions import refresh, set_cookies, start, stored, venue_subject

pytestmark = pytest.mark.asyncio(loop_scope="session")

SLACK = timedelta(seconds=30)  # test run time


def admin_subject(admin: AdminUser) -> Subject:
    return Subject(SubjectType.ADMIN, admin.id)


async def age_family(db: AsyncSession, raw: str, by: timedelta) -> None:
    """Make the login look `by` older: every token of its family."""
    token = await stored(db, raw)
    await db.execute(
        update(AuthToken)
        .where(AuthToken.family_id == token.family_id)
        .values(created_at=AuthToken.created_at - by)
    )
    await db.commit()


async def expired_entries(db: AsyncSession) -> list[AuditLog]:
    return list(
        await db.scalars(
            select(AuditLog)
            .where(AuditLog.action == "auth.session_expired")
            .execution_options(populate_existing=True)
        )
    )


@pytest.mark.parametrize(
    ("subject_type", "idle", "longest"),
    [
        (SubjectType.ADMIN, timedelta(hours=1), timedelta(hours=12)),
        (SubjectType.VENUE_MEMBER, timedelta(days=7), timedelta(days=30)),
        (SubjectType.USER, timedelta(days=30), timedelta(days=90)),
    ],
)
def test_the_agreed_limits(subject_type: SubjectType, idle, longest) -> None:
    assert session_limits(subject_type) == (idle, longest)


async def test_an_admin_token_lasts_an_hour_and_the_cookie_12_hours(
    api: AsyncClient, db: AsyncSession, admin: AdminUser
) -> None:
    issued = await start(db, admin_subject(admin))
    now = datetime.now(UTC)

    token = await stored(db, issued.refresh_token)
    assert abs(token.expires_at - (now + timedelta(hours=1))) < SLACK
    assert abs(issued.refresh_expires_at - (now + timedelta(hours=12))) < SLACK
    response = await refresh(api, "admin", issued.refresh_token)
    assert response.status_code == 200, response.text
    cookie = set_cookies(response)["nx_admin_rt"]["nx_admin_rt"]
    assert abs(int(cookie["max-age"]) - 12 * 3600) < SLACK.total_seconds()


async def test_unused_too_long(api: AsyncClient, db: AsyncSession, member: VenueMember) -> None:
    member_id = member.id
    issued = await start(db, venue_subject(member))
    await db.execute(
        update(AuthToken)
        .where(AuthToken.venue_member_id == member_id)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db.commit()

    first = await refresh(api, "venue", issued.refresh_token)
    again = await refresh(api, "venue", issued.refresh_token)

    assert first.status_code == 401
    assert first.json()["error"]["code"] == "auth.session_expired"
    # The login is gone now: a retry is an ordinary refusal, not recorded again.
    assert again.json()["error"]["code"] == "auth.not_authenticated"
    (entry,) = await expired_entries(db)
    assert (entry.actor_type, entry.actor_id) == (ActorType.SYSTEM, None)
    assert (entry.entity_type, entry.entity_id) == ("venue_members", str(member_id))
    assert entry.after == {"reason": "idle"}
    token = await stored(db, issued.refresh_token)
    assert token.revoke_reason == RevokeReason.EXPIRED


async def test_an_admin_must_log_in_again_after_12_hours(
    api: AsyncClient, db: AsyncSession, admin: AdminUser
) -> None:
    issued = await start(db, admin_subject(admin))
    await age_family(db, issued.refresh_token, timedelta(hours=12, minutes=1))

    response = await refresh(api, "admin", issued.refresh_token)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.session_expired"
    (entry,) = await expired_entries(db)
    assert (entry.entity_type, entry.after) == ("admin_users", {"reason": "max_age"})


async def test_used_often_still_ends_at_the_longest_time(
    api: AsyncClient, db: AsyncSession, admin: AdminUser
) -> None:
    """Logged in 11.5 hours ago: the new token ends with the login, not an hour from now."""
    issued = await start(db, admin_subject(admin))
    await age_family(db, issued.refresh_token, timedelta(hours=11, minutes=30))

    response = await refresh(api, "admin", issued.refresh_token)

    assert response.status_code == 200, response.text
    newest = await db.scalar(
        select(AuthToken)
        .where(AuthToken.admin_user_id == admin.id, AuthToken.used_at.is_(None))
        .execution_options(populate_existing=True)
    )
    remaining = newest.expires_at - datetime.now(UTC)
    assert timedelta(minutes=29) < remaining < timedelta(minutes=31)


async def test_a_customer_stays_logged_in_a_month_unused(db: AsyncSession, user: User) -> None:
    issued = await start(db, Subject(SubjectType.USER, user.id))
    now = datetime.now(UTC)

    token = await stored(db, issued.refresh_token)
    assert abs(token.expires_at - (now + timedelta(days=30))) < SLACK
    assert abs(issued.refresh_expires_at - (now + timedelta(days=90))) < SLACK
