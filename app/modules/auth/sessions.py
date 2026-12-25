"""Login sessions: a short-lived access JWT plus a rotating refresh token.

Refresh tokens are stored hashed in `auth_tokens` (token_type `refresh`). Every refresh marks
the old token used and issues a new one in the same `family_id`. If an already-used token is
presented again later, someone else has a copy of it: the whole family is revoked.

Automatic logout (team decision, 25 Dec 2026; `session_limits`): a login ends when it goes
unused for its idle time (each refresh token expires that long after it is issued) and in any
case its longest time after logging in (the family's first token). The refresh cookie lives
until that longest time, so a late refresh still reaches us: it is refused with
`auth.session_expired`, the family is revoked and `auth.session_expired` is audited.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.modules.admin_users.models import AdminUser
from app.modules.audit.models import ActorType
from app.modules.audit.service import Actor, record
from app.modules.auth.access_tokens import create_access_token
from app.modules.auth.enums import AccountStatus, RevokeReason, SubjectType, TokenType
from app.modules.auth.exceptions import NotAuthenticatedException, SessionExpiredException
from app.modules.auth.models import AuthToken
from app.modules.auth.tokens import hash_token, new_token
from app.modules.users.models import User, UserStatus
from app.modules.venues.models import Venue, VenueMember

logger = get_logger(__name__)

# Two browser tabs can refresh with the same cookie at almost the same time. A reuse inside
# this window is treated as that race (the request just fails), not as a stolen token.
REUSE_GRACE = timedelta(seconds=10)

# The account a session belongs to, as the audit log names it.
SUBJECT_TABLE = {
    SubjectType.USER: "users",
    SubjectType.VENUE_MEMBER: "venue_members",
    SubjectType.ADMIN: "admin_users",
}

SUBJECT_COLUMN = {
    SubjectType.USER: AuthToken.user_id,
    SubjectType.VENUE_MEMBER: AuthToken.venue_member_id,
    SubjectType.ADMIN: AuthToken.admin_user_id,
}


def session_limits(subject_type: str) -> tuple[timedelta, timedelta]:
    """(idle, longest) for a kind of login, from the settings."""
    match SubjectType(subject_type):
        case SubjectType.ADMIN:
            return (
                timedelta(minutes=settings.ADMIN_SESSION_IDLE_MINUTES),
                timedelta(hours=settings.ADMIN_SESSION_MAX_HOURS),
            )
        case SubjectType.VENUE_MEMBER:
            return (
                timedelta(days=settings.VENUE_SESSION_IDLE_DAYS),
                timedelta(days=settings.VENUE_SESSION_MAX_DAYS),
            )
        case SubjectType.USER:
            return (
                timedelta(days=settings.CUSTOMER_SESSION_IDLE_DAYS),
                timedelta(days=settings.CUSTOMER_SESSION_MAX_DAYS),
            )
    raise ValueError(f"No session limits for {subject_type}")


@dataclass(frozen=True, slots=True)
class Subject:
    type: SubjectType
    id: uuid.UUID
    # Venue members only: carried in the access token so venue routes know the venue.
    venue_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class IssuedSession:
    subject: Subject
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    # When the login ends at the latest: the refresh cookie lives until then (the token itself
    # may expire sooner, after the idle time).
    refresh_expires_at: datetime


async def active_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.scalar(
        select(User).where(
            User.id == user_id, User.status == UserStatus.ACTIVE, User.deleted_at.is_(None)
        )
    )


async def active_venue_member(session: AsyncSession, member_id: uuid.UUID) -> VenueMember | None:
    """The member, if it is active and its venue has not been deleted."""
    return await session.scalar(
        select(VenueMember)
        .join(Venue, Venue.id == VenueMember.venue_id)
        .where(
            VenueMember.id == member_id,
            VenueMember.status == AccountStatus.ACTIVE,
            Venue.deleted_at.is_(None),
        )
    )


async def enabled_venue_member(session: AsyncSession, member_id: uuid.UUID) -> VenueMember | None:
    """Active or still invited (for the set-password and forgot-password links)."""
    return await session.scalar(
        select(VenueMember)
        .join(Venue, Venue.id == VenueMember.venue_id)
        .where(
            VenueMember.id == member_id,
            VenueMember.status != AccountStatus.DISABLED,
            Venue.deleted_at.is_(None),
        )
    )


async def active_admin(session: AsyncSession, admin_id: uuid.UUID) -> AdminUser | None:
    return await session.scalar(
        select(AdminUser).where(AdminUser.id == admin_id, AdminUser.status == AccountStatus.ACTIVE)
    )


async def enabled_admin(session: AsyncSession, admin_id: uuid.UUID) -> AdminUser | None:
    """Active or still invited (for the set-password and forgot-password links)."""
    return await session.scalar(
        select(AdminUser).where(
            AdminUser.id == admin_id, AdminUser.status != AccountStatus.DISABLED
        )
    )


class SessionService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def start(
        self, subject: Subject, *, ip: str | None = None, user_agent: str | None = None
    ) -> IssuedSession:
        """A new login: a fresh refresh-token family."""
        return await self._issue(
            subject, uuid.uuid4(), started_at=datetime.now(UTC), ip=ip, user_agent=user_agent
        )

    async def refresh(
        self,
        raw_refresh_token: str,
        subject_type: SubjectType,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
        who: Actor | None = None,
    ) -> IssuedSession:
        """Swap a refresh token for a new session. Raises NotAuthenticated if it can't be used.

        A reused token (someone else has a copy) is audited, with `who` as the request that
        brought it; ordinary refreshes are not."""
        now = datetime.now(UTC)
        token = await self.session.scalar(
            select(AuthToken)
            .where(
                AuthToken.token_hash == hash_token(raw_refresh_token),
                AuthToken.token_type == TokenType.REFRESH,
            )
            .with_for_update()
        )
        if token is None or token.subject_type != subject_type or token.revoked_at is not None:
            raise NotAuthenticatedException()

        if token.used_at is not None:
            if now - token.used_at > REUSE_GRACE:
                logger.warning(
                    "Reused refresh token: revoking session family %s (%s)",
                    token.family_id,
                    token.subject_type,
                )
                await self._revoke_family(token.family_id, now, RevokeReason.REUSE_DETECTED)
                await record(
                    self.session,
                    who or Actor(ActorType.PUBLIC, None, ip=ip),
                    "auth.session_reuse_detected",
                    *_account_of(token),
                )
                # Keep the revocation (and its entry) even though this request fails.
                await self.session.commit()
            raise NotAuthenticatedException()

        started_at = await self._started_at(token)
        _, longest = session_limits(token.subject_type)
        if started_at + longest <= now or token.expires_at <= now:
            await self._expire(
                token, now, started_at + longest <= now, who or Actor(ActorType.PUBLIC, None, ip=ip)
            )
            raise SessionExpiredException()

        subject = await self._active_subject(token)
        if subject is None:
            await self._revoke_family(token.family_id, now, RevokeReason.ACCOUNT_DISABLED)
            await self.session.commit()
            raise NotAuthenticatedException()

        token.used_at = now
        return await self._issue(
            subject, token.family_id, started_at=started_at, ip=ip, user_agent=user_agent
        )

    async def _started_at(self, token: AuthToken) -> datetime:
        """When this login began: its family's first refresh token."""
        if token.family_id is None:
            return token.created_at
        first = await self.session.scalar(
            select(func.min(AuthToken.created_at)).where(
                AuthToken.family_id == token.family_id,
                AuthToken.token_type == TokenType.REFRESH,
            )
        )
        return first or token.created_at

    async def _expire(self, token: AuthToken, now: datetime, too_old: bool, who: Actor) -> None:
        """Automatic logout: the family stops working, and the entry is kept although the
        request fails. Revoking it means a retry with the same cookie isn't recorded again."""
        await self._revoke_family(token.family_id, now, RevokeReason.EXPIRED)
        token.revoked_at = token.revoked_at or now
        await record(
            self.session,
            who.acting_as(ActorType.SYSTEM, None),
            "auth.session_expired",
            *_account_of(token),
            after={"reason": "max_age" if too_old else "idle"},
        )
        await self.session.commit()

    async def end(self, raw_refresh_token: str, subject_type: SubjectType, *, who: Actor) -> None:
        """Logout: revoke the session family of this refresh token. Unknown tokens are ignored.
        `who` is the request; the audit entry names the account that logged out."""
        token = await self.session.scalar(
            select(AuthToken).where(
                AuthToken.token_hash == hash_token(raw_refresh_token),
                AuthToken.token_type == TokenType.REFRESH,
                AuthToken.subject_type == subject_type,
            )
        )
        if token is not None:
            await self._revoke_family(token.family_id, datetime.now(UTC), RevokeReason.LOGOUT)
            table, account_id = _account_of(token)
            account = who.acting_as(
                ActorType(token.subject_type), uuid.UUID(account_id) if account_id else None
            )
            await record(self.session, account, "auth.logout", table, account_id)

    async def end_all(
        self, subject: Subject, reason: RevokeReason, *, keep_family: uuid.UUID | None = None
    ) -> int:
        """Revoke every session of `subject`, except `keep_family` (the one in use, if given).

        Used by password change (keep the current session) and reset or deactivation (keep none).
        """
        query = update(AuthToken).where(
            SUBJECT_COLUMN[subject.type] == subject.id,
            AuthToken.token_type == TokenType.REFRESH,
            AuthToken.revoked_at.is_(None),
        )
        if keep_family is not None:
            query = query.where(AuthToken.family_id != keep_family)
        result = await self.session.execute(
            query.values(revoked_at=datetime.now(UTC), revoke_reason=reason)
        )
        return result.rowcount or 0

    async def _issue(
        self,
        subject: Subject,
        family_id: uuid.UUID | None,
        *,
        started_at: datetime,
        ip: str | None,
        user_agent: str | None,
    ) -> IssuedSession:
        now = datetime.now(UTC)
        raw = new_token()
        idle, longest = session_limits(subject.type)
        ends_at = started_at + longest
        self.session.add(
            AuthToken(
                subject_type=subject.type,
                **{SUBJECT_COLUMN[subject.type].key: subject.id},
                token_type=TokenType.REFRESH,
                token_hash=hash_token(raw),
                expires_at=min(now + idle, ends_at),
                family_id=family_id,
                ip_address=ip,
                user_agent=user_agent,
            )
        )
        await self.session.flush()
        return IssuedSession(
            subject=subject,
            access_token=create_access_token(
                subject.type, subject.id, venue_id=subject.venue_id, now=now
            ),
            access_expires_at=now + timedelta(minutes=settings.ACCESS_TOKEN_TTL_MINUTES),
            refresh_token=raw,
            refresh_expires_at=ends_at,
        )

    async def _active_subject(self, token: AuthToken) -> Subject | None:
        match token.subject_type:
            case SubjectType.USER:
                user = await active_user(self.session, token.user_id)
                return Subject(SubjectType.USER, user.id) if user else None
            case SubjectType.VENUE_MEMBER:
                member = await active_venue_member(self.session, token.venue_member_id)
                return (
                    Subject(SubjectType.VENUE_MEMBER, member.id, venue_id=member.venue_id)
                    if member
                    else None
                )
            case SubjectType.ADMIN:
                admin = await active_admin(self.session, token.admin_user_id)
                return Subject(SubjectType.ADMIN, admin.id) if admin else None
        return None

    async def _revoke_family(
        self, family_id: uuid.UUID | None, now: datetime, reason: RevokeReason
    ) -> None:
        if family_id is None:
            return
        await self.session.execute(
            update(AuthToken)
            .where(AuthToken.family_id == family_id, AuthToken.revoked_at.is_(None))
            .values(revoked_at=now, revoke_reason=reason)
        )


def _account_of(token: AuthToken) -> tuple[str, str | None]:
    """The audit entry's record for a session: the account's table and id."""
    subject_type = SubjectType(token.subject_type)
    account_id = {
        SubjectType.USER: token.user_id,
        SubjectType.VENUE_MEMBER: token.venue_member_id,
        SubjectType.ADMIN: token.admin_user_id,
    }[subject_type]
    return SUBJECT_TABLE[subject_type], str(account_id) if account_id else None
