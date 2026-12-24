"""The "apply as a venue" form: verify the email with a code, then submit.

Emails are returned, not sent: the router sends them after the response.
"""

from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.email import EmailMessage
from app.clients.google_maps import GoogleMapsClient
from app.core import rate_limit
from app.core.config import settings
from app.modules.audit.service import Actor, record
from app.modules.auth import messages as auth_messages
from app.modules.auth.emails import is_disposable, normalize_email
from app.modules.auth.enums import OtpPurpose
from app.modules.auth.exceptions import EmailNotAllowedException
from app.modules.auth.otp import EmailCodes
from app.modules.locations.models import City, CityStatus
from app.modules.venue_applications import messages
from app.modules.venue_applications.exceptions import (
    ApplicationCityInvalidException,
    ApplicationDuplicateException,
    ApplicationPendingException,
    ApplicationRateLimitedException,
    EmailCheckRateLimitedException,
    EmailHasVenueLoginException,
    VerificationExpiredException,
)
from app.modules.venue_applications.models import (
    OPEN_STATUSES,
    VenueApplication,
)
from app.modules.venue_applications.schemas import ApplicationCreate
from app.modules.venues.models import VenueMember

MAX_APPLICATIONS_PER_IP_PER_DAY = 5
# The email step says when an address is already taken (agreed by the team, 5 Nov 2026). This caps
# how many such answers one connection gets, so it is slow to use for checking addresses.
MAX_TAKEN_ANSWERS_PER_IP_PER_HOUR = 5
TAKEN_ANSWERS_WINDOW_SECONDS = 60 * 60
DAY = 24 * 60 * 60
CODE_PURPOSE_TEXT = "verify your email for your Notchs venue application"


class VenueApplicationService:
    def __init__(self, session: AsyncSession, redis: Redis, maps: GoogleMapsClient) -> None:
        self.session = session
        self.maps = maps
        self.codes = EmailCodes(redis)
        self.redis = redis

    async def send_code(self, email: str, *, who: Actor) -> EmailMessage:
        """Code for the application form. An address that already has a pending application or a
        venue login is told so here and gets no code: an exception to CLAUDE.md's generic-message
        rule, agreed by the team on 5 Nov 2026. Submit still refuses duplicates as a safety net."""
        email = normalize_email(email)
        ip = who.ip
        if is_disposable(email):
            raise EmailNotAllowedException()
        await self._refuse_taken(email, ip=ip)
        code = await self.codes.issue(OtpPurpose.APPLICATION, email, ip=ip or "unknown")
        # No application exists yet, and the address isn't kept: the entry says only that it
        # happened, and from where.
        await record(self.session, who, "application.email_code_sent", "venue_applications", None)
        return auth_messages.email_code_email(to=email, code=code, purpose=CODE_PURPOSE_TEXT)

    async def verify_code(self, email: str, code: str, *, who: Actor) -> str:
        """Check the code and return the verification token the form submits with."""
        await self.codes.verify(OtpPurpose.APPLICATION, email, code)
        token = await self.codes.issue_verification_token(email)
        await record(self.session, who, "application.email_verified", "venue_applications", None)
        return token

    async def submit(
        self, form: ApplicationCreate, *, who: Actor
    ) -> tuple[VenueApplication, EmailMessage | None]:
        """Save a pending application. Returns it and the team's heads-up email, if one is set.

        The verification token is only used up once the application is saved, so a rejected
        submit (a typo in the form, say) can be fixed and sent again.
        """
        ip = who.ip
        email = await self.codes.peek_verification_token(form.verification_token)
        if email is None:
            raise VerificationExpiredException()
        if not await rate_limit.hit(
            self.redis,
            f"rl:apply:ip:{ip or 'unknown'}",
            limit=MAX_APPLICATIONS_PER_IP_PER_DAY,
            window_seconds=DAY,
        ):
            raise ApplicationRateLimitedException()

        fields = form.model_dump(exclude={"verification_token", "phone"})
        # Before the first query, so no database connection waits on Google. Without a pin the
        # application still goes through: the admin sets the location.
        if form.latitude is None and (pin := await self.maps.find_pin(form.google_maps_url)):
            fields |= pin._asdict()

        city = await self.session.get(City, form.city_id)
        if city is None or city.status != CityStatus.LIVE:
            raise ApplicationCityInvalidException()
        if await self._email_taken(email):
            raise ApplicationDuplicateException()

        application = VenueApplication(
            **fields,
            phone_e164=form.phone,
            email=email,
            email_verified_at=datetime.now(UTC),
        )
        self.session.add(application)
        try:
            # The partial unique index is the final guard against two submits at once.
            async with self.session.begin_nested():
                await self.session.flush()
        except IntegrityError as exc:
            raise ApplicationDuplicateException() from exc

        await self.codes.consume_verification_token(form.verification_token)
        await record(
            self.session,
            who,
            "application.submitted",
            "venue_applications",
            application.application_code,
            after={"status": application.status, "category": application.category},
        )
        notice = (
            messages.new_application_email(
                to=settings.ADMIN_NOTIFY_EMAIL, application=application, city=city.name
            )
            if settings.ADMIN_NOTIFY_EMAIL
            else None
        )
        return application, notice

    async def _refuse_taken(self, email: str, *, ip: str | None) -> None:
        """The limit is checked before looking the address up, so a 429 never says whether this
        address is taken. Only "taken" answers count towards it."""
        key = f"rl:apply:taken:ip:{ip or 'unknown'}"
        if await rate_limit.is_limited(self.redis, key, limit=MAX_TAKEN_ANSWERS_PER_IP_PER_HOUR):
            raise EmailCheckRateLimitedException()
        pending = await self.session.scalar(
            select(
                exists().where(
                    VenueApplication.email == email,
                    VenueApplication.status.in_(OPEN_STATUSES),
                )
            )
        )
        member = await self.session.scalar(select(exists().where(VenueMember.email == email)))
        if not (pending or member):
            return
        await rate_limit.hit(
            self.redis,
            key,
            limit=MAX_TAKEN_ANSWERS_PER_IP_PER_HOUR,
            window_seconds=TAKEN_ANSWERS_WINDOW_SECONDS,
        )
        raise EmailHasVenueLoginException() if member else ApplicationPendingException()

    async def _email_taken(self, email: str) -> bool:
        """A pending application or an existing venue login already uses this address."""
        pending = exists().where(
            VenueApplication.email == email,
            VenueApplication.status.in_(OPEN_STATUSES),
        )
        member = exists().where(VenueMember.email == email)
        return bool(await self.session.scalar(select(pending | member)))
