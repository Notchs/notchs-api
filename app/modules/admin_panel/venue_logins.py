"""Helping a venue's owner get in (team decision, 25 Dec 2026), from the venue's admin page:

    send a link     a new set-password link to the owner's email: the welcome email while they
                    have never set a password, a password-reset email after. Older links stop
                    working.
    fix the email   when the email on the application was wrong. The old address may belong to
                    someone else, who may have used the link sent there: so the password is
                    cleared, every session and link ends, and only the new address gets a link.
                    The old address is not told (it may be a stranger's).
    sign out        ends every session of the owner (a lost phone).
    unblock         lifts the 15-minute lock after too many wrong passwords.

Admins only (role `admin`). Every action is audited with the login's id, never an email. The
caller sends the returned email through the email queue, after the request has been saved.
"""

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.email import EmailMessage
from app.core.logging import get_logger
from app.modules.admin_panel.exceptions import (
    AdminVenueLoginDisabledException,
    AdminVenueLoginNotFoundException,
    AdminVenueNotFoundException,
)
from app.modules.admin_panel.repository import AdminPanelRepository
from app.modules.audit.service import Actor, record
from app.modules.auth.emails import is_disposable, normalize_email
from app.modules.auth.enums import AccountStatus, RevokeReason, TokenType
from app.modules.auth.exceptions import (
    EmailNotAllowedException,
    EmailTakenException,
    EmailUnchangedException,
)
from app.modules.auth.models import AuthToken
from app.modules.auth.sessions import SessionService
from app.modules.auth.venue_auth import VENUE_MEMBERS, VenueAuthService, venue_subject
from app.modules.venues.models import Venue, VenueMember, VenueMemberRole

logger = get_logger(__name__)

# Login links that set a password: both stop working when the email is fixed.
PASSWORD_LINKS = (TokenType.SET_PASSWORD, TokenType.PASSWORD_RESET)


def _glob_escape(text: str) -> str:
    """For a Redis SCAN pattern: the text matched literally."""
    for char in "\\*?[]":
        text = text.replace(char, f"\\{char}")
    return text


class VenueLoginHelpService:
    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self.session = session
        self.redis = redis
        self.repository = AdminPanelRepository(session)
        self.auth = VenueAuthService(session, redis)
        self.sessions = SessionService(session)

    async def send_link(self, who: Actor, venue_code: str) -> EmailMessage:
        venue, member = await self._owner(venue_code)
        if member.status == AccountStatus.DISABLED:
            raise AdminVenueLoginDisabledException()
        message, kind = await self._link(member, venue)
        await self._record(who, member, "venue_member.link_sent", {"link": kind})
        return message

    async def change_email(self, who: Actor, venue_code: str, new_email: str) -> EmailMessage:
        venue, member = await self._owner(venue_code)
        if member.status == AccountStatus.DISABLED:
            raise AdminVenueLoginDisabledException()
        email = normalize_email(new_email)
        if email == member.email:
            raise EmailUnchangedException()
        if is_disposable(email):
            raise EmailNotAllowedException()
        if await self.session.scalar(select(exists().where(VenueMember.email == email))):
            raise EmailTakenException()
        try:
            async with self.session.begin_nested():
                member.email = email
                await self.session.flush()
        except IntegrityError as exc:  # taken a moment ago
            raise EmailTakenException() from exc

        # Whoever had the old address may have set the password: start again from the link.
        had_password = member.password_hash is not None
        member.password_hash = None
        member.password_changed_at = None
        member.status = AccountStatus.INVITED
        await self.sessions.end_all(venue_subject(member), RevokeReason.ADMIN)
        await self._revoke_links(member)
        await self.redis.delete(f"emailchange:{member.id}")  # a change the owner had started
        await self.session.flush()
        await self._record(who, member, "venue_member.email_changed", {"login_reset": had_password})
        message, kind = await self._link(member, venue)
        await self._record(who, member, "venue_member.link_sent", {"link": kind})
        return message

    async def sign_out(self, who: Actor, venue_code: str) -> None:
        _, member = await self._owner(venue_code)
        await self.sessions.end_all(venue_subject(member), RevokeReason.ADMIN)
        await self._record(who, member, "venue_member.signed_out")

    async def unblock(self, who: Actor, venue_code: str) -> bool:
        """Lifts the wrong-password locks (password_auth.py). True if there was one."""
        _, member = await self._owner(venue_code)
        kind = VENUE_MEMBERS.key
        keys = [
            key
            async for key in self.redis.scan_iter(
                match=f"rl:login:{kind}:{_glob_escape(member.email)}:*"
            )
        ]
        keys.append(f"rl:reauth:{kind}:{member.id}")
        removed = await self.redis.delete(*keys)
        await self._record(who, member, "venue_member.unblocked", {"was_blocked": removed > 0})
        return removed > 0

    async def _owner(self, venue_code: str) -> tuple[Venue, VenueMember]:
        venue = await self.repository.venue_by_code(venue_code)
        if venue is None:
            raise AdminVenueNotFoundException()
        member = await self.session.scalar(
            select(VenueMember)
            .where(VenueMember.venue_id == venue.id, VenueMember.role == VenueMemberRole.OWNER)
            .order_by(VenueMember.created_at)
            .limit(1)
            .with_for_update()
        )
        if member is None:
            raise AdminVenueLoginNotFoundException()
        return venue, member

    async def _link(self, member: VenueMember, venue: Venue) -> tuple[EmailMessage, str]:
        if member.status == AccountStatus.INVITED:
            return await self.auth.welcome_email(member, venue), "welcome"
        raw = await self.auth.passwords.tokens.issue(
            venue_subject(member), TokenType.PASSWORD_RESET
        )
        return VENUE_MEMBERS.reset_email(member, raw), "reset"

    async def _revoke_links(self, member: VenueMember) -> None:
        await self.session.execute(
            update(AuthToken)
            .where(
                AuthToken.venue_member_id == member.id,
                AuthToken.token_type.in_(PASSWORD_LINKS),
                AuthToken.used_at.is_(None),
                AuthToken.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(UTC), revoke_reason=RevokeReason.ADMIN)
        )

    async def _record(
        self, who: Actor, member: VenueMember, action: str, after: dict[str, object] | None = None
    ) -> None:
        await record(self.session, who, action, "venue_members", str(member.id), after=after)
        logger.info("Admin %s: %s for venue login %s", who.id, action, member.id)
