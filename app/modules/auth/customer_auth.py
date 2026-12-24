"""Customer login: a single-use link sent by the WhatsApp bot.

The customer sends LOGIN on WhatsApp; the bot calls `issue_login_link` and replies with the
link; the customer site's /login/verify page POSTs the token to `/auth/customer/consume`.
Opening the link alone changes nothing, because WhatsApp link previews fetch it too.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import rate_limit
from app.core.config import settings
from app.modules.audit.models import ActorType
from app.modules.audit.service import Actor, record, record_and_keep
from app.modules.auth.enums import SubjectType, TokenType
from app.modules.auth.exceptions import AuthRateLimitedException, TokenInvalidException
from app.modules.auth.one_time_tokens import OneTimeTokenService
from app.modules.auth.sessions import IssuedSession, SessionService, Subject, active_user
from app.modules.users.models import User

MAX_LINKS_PER_WINDOW = 3
LINK_WINDOW_SECONDS = 15 * 60


def user_subject(user: User) -> Subject:
    return Subject(SubjectType.USER, user.id)


def login_link(raw_token: str) -> str:
    return f"{settings.CUSTOMER_APP_URL}/login/verify?{urlencode({'token': raw_token})}"


@dataclass(frozen=True, slots=True)
class CustomerLogin:
    user: User
    session: IssuedSession


class CustomerAuthService:
    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self.session = session
        self.redis = redis
        self.tokens = OneTimeTokenService(session)
        self.sessions = SessionService(session)

    async def issue_login_link(self, user: User) -> str:
        """For the WhatsApp bot's reply to LOGIN. A new link cancels the older one.

        Raises AuthRateLimited after 3 links in 15 minutes; raises TokenInvalid for a blocked
        or deleted customer, so the bot never sends them a link. Both are audited as
        `auth.login_link_refused`, in the bot's transaction (the bot catches them)."""
        who = Actor(ActorType.USER, user.id)
        try:
            raw = await self._issue_link_token(user)
        except AuthRateLimitedException:
            await self._link_refused(who, user, "rate_limited")
            raise
        except TokenInvalidException:
            await self._link_refused(who, user, "account_inactive")
            raise
        await record(self.session, who, "auth.login_link_sent", "users", str(user.id))
        return login_link(raw)

    async def dev_login(self, user: User, *, who: Actor, user_agent: str | None) -> CustomerLogin:
        """`POST /dev/login-as-customer` (never in production): the same single-use link token the
        bot would send, used at once. Same checks and the same 3-per-15-minutes limit."""
        raw = await self._issue_link_token(user)
        return await self.consume(raw, who=who, user_agent=user_agent)

    async def _issue_link_token(self, user: User) -> str:
        if await active_user(self.session, user.id) is None:
            raise TokenInvalidException()
        if not await rate_limit.hit(
            self.redis,
            f"rl:magic:{user.id}",
            limit=MAX_LINKS_PER_WINDOW,
            window_seconds=LINK_WINDOW_SECONDS,
        ):
            raise AuthRateLimitedException("Too many login links. Try again in 15 minutes.")
        return await self.tokens.issue(user_subject(user), TokenType.MAGIC_LINK)

    async def _link_refused(self, who: Actor, user: User, reason: str) -> None:
        await record(
            self.session,
            who,
            "auth.login_link_refused",
            "users",
            str(user.id),
            after={"reason": reason},
        )

    async def consume(self, raw_token: str, *, who: Actor, user_agent: str | None) -> CustomerLogin:
        """Use the link once and start a session. Blocked and deleted customers get the same
        "invalid or expired" error as a bad link.

        A failed try is audited and kept although the request fails: `invalid_link` (unknown,
        used or expired; no account is named) or `account_inactive`."""
        try:
            token = await self.tokens.consume(raw_token, (TokenType.MAGIC_LINK,), SubjectType.USER)
        except TokenInvalidException:
            await self._login_failed(who, None, "invalid_link")
            raise
        user = await active_user(self.session, token.user_id) if token.user_id else None
        if user is None:
            # The link is used up either way: it was single-use, and its owner can't log in.
            await self._login_failed(who, token.user_id, "account_inactive")
            raise TokenInvalidException()
        user.last_seen_at = datetime.now(UTC)
        issued = await self.sessions.start(user_subject(user), ip=who.ip, user_agent=user_agent)
        await record(
            self.session,
            who.acting_as(ActorType.USER, user.id),
            "auth.login",
            "users",
            str(user.id),
        )
        return CustomerLogin(user=user, session=issued)

    async def _login_failed(self, who: Actor, user_id: uuid.UUID | None, reason: str) -> None:
        await record_and_keep(
            self.session,
            who,
            "auth.login_failed",
            "users",
            str(user_id) if user_id else None,
            after={"reason": reason},
        )
