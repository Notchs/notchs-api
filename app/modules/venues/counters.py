"""The venue's counter phone: the spare phone at the counter that shows the rotating QR code.

One counter per venue for now (a partial unique index enforces it). The flow:

    owner: POST /venue/counter/pairing-link   -> 10-minute single-use link (creates the counter
                                                 the first time)
    phone: POST /display/pair {token}         -> long-lived device cookie `nx_device`; a fresh
                                                 TOTP secret, so a replaced phone's codes stop
    phone: GET  /display/config               -> venue, label, TOTP secret and interval; the
                                                 phone makes the codes itself, offline
    phone: POST /display/heartbeat            -> "I'm on", shown to the owner

The device cookie only works on /display/*, never on the dashboard.

Every step is in the audit log, as `counter_devices`, `<venue code>/counter` (so a venue's page
in the log finds it). Pairing is done by the phone itself (actor `device`).
"""

import base64
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common import crypto
from app.core import rate_limit
from app.core.config import settings
from app.core.logging import get_logger
from app.modules.audit.models import ActorType
from app.modules.audit.service import Actor, record
from app.modules.auth.enums import SubjectType, TokenType
from app.modules.auth.exceptions import TokenInvalidException
from app.modules.auth.one_time_tokens import OneTimeTokenService
from app.modules.auth.sessions import Subject, active_venue_member
from app.modules.auth.tokens import hash_token, lifetime, new_token
from app.modules.venues import scan_codes
from app.modules.venues.counter_schemas import (
    CodeSettingsOut,
    CounterOut,
    DisplayConfigOut,
    DisplayScanOut,
    DisplayVenueOut,
    PairingLinkOut,
)
from app.modules.venues.exceptions import (
    CounterNotFoundException,
    CounterRateLimitedException,
    DevicePairAgainException,
)
from app.modules.venues.models import (
    CounterDevice,
    CounterRevokeReason,
    CounterStatus,
    Venue,
    VenueMember,
    VenueStatus,
)

logger = get_logger(__name__)

TOTP_SECRET_BYTES = 20  # 160 bits, the RFC 4226 recommendation
ONLINE_WITHIN = timedelta(minutes=2)
HEARTBEAT_EVERY = timedelta(minutes=1)  # last_seen_at is written at most this often
MAX_PAIRING_LINKS_PER_HOUR = 10


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(TOTP_SECRET_BYTES)).decode().rstrip("=")


def pairing_url(raw_token: str) -> str:
    return f"{settings.VENUE_APP_URL}/display/pair?token={raw_token}"


def counter_out(counter: CounterDevice, now: datetime | None = None) -> CounterOut:
    now = now or datetime.now(UTC)
    paired = counter.token_hash is not None
    return CounterOut(
        id=counter.id,
        counter_name=counter.label,
        paired=paired,
        paired_at=counter.paired_at,
        last_seen_at=counter.last_seen_at,
        online=paired
        and counter.last_seen_at is not None
        and now - counter.last_seen_at <= ONLINE_WITHIN,
        code_changes_every_seconds=counter.code_interval_s,
    )


@dataclass(frozen=True, slots=True)
class PairedDevice:
    counter: CounterDevice
    venue: Venue
    device_token: str  # raw, for the cookie; only exists right after pairing


class CounterService:
    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self.session = session
        self.redis = redis
        self.tokens = OneTimeTokenService(session)

    # --- owner side ------------------------------------------------------------------

    async def get(self, member: VenueMember) -> CounterDevice:
        counter = await self._active(member.venue_id)
        if counter is None:
            raise CounterNotFoundException()
        return counter

    async def pairing_link(self, member: VenueMember, *, who: Actor) -> PairingLinkOut:
        """A link for the counter phone. Creates the venue's counter the first time; after that
        the same counter is re-paired (the old phone keeps working until the new one pairs)."""
        if not await rate_limit.hit(
            self.redis,
            f"rl:pairing:{member.venue_id}",
            limit=MAX_PAIRING_LINKS_PER_HOUR,
            window_seconds=3600,
        ):
            raise CounterRateLimitedException()
        new_counter = await self._active(member.venue_id) is None
        if new_counter:
            self.session.add(
                CounterDevice(
                    venue_id=member.venue_id, totp_secret_enc=crypto.encrypt(new_totp_secret())
                )
            )
            await self.session.flush()
        subject = Subject(SubjectType.VENUE_MEMBER, member.id, venue_id=member.venue_id)
        raw = await self.tokens.issue(subject, TokenType.DEVICE_PAIRING, ip=who.ip)
        await self._record(
            who, member.venue_id, "counter.pairing_link_created", after={"new_counter": new_counter}
        )
        return PairingLinkOut(
            url=pairing_url(raw),
            expires_at=datetime.now(UTC) + lifetime(TokenType.DEVICE_PAIRING),
        )

    async def rename(self, member: VenueMember, label: str, *, who: Actor) -> CounterDevice:
        counter = await self.get(member)
        before = counter.label
        counter.label = label
        await self.session.flush()
        await self.session.refresh(counter)
        if counter.label != before:
            await self._record(
                who,
                member.venue_id,
                "counter.renamed",
                before={"label": before},
                after={"label": counter.label},
            )
        return counter

    async def unpair(self, member: VenueMember, *, who: Actor) -> None:
        """Remove the counter. Its phone stops working on its next call; the row stays as
        history and the next pairing link starts a new counter."""
        counter = await self.get(member)
        counter.status = CounterStatus.REVOKED
        counter.revoked_at = datetime.now(UTC)
        counter.revoke_reason = CounterRevokeReason.REMOVED_BY_VENUE
        counter.revoked_by_member_id = member.id
        counter.token_hash = None
        await self.session.flush()
        await self._record(
            who,
            member.venue_id,
            "counter.unpaired",
            before={"status": CounterStatus.ACTIVE},
            after={"status": counter.status, "revoke_reason": counter.revoke_reason},
        )

    async def _record(
        self,
        who: Actor,
        venue_id: uuid.UUID,
        action: str,
        *,
        before: dict[str, object] | None = None,
        after: dict[str, object] | None = None,
    ) -> None:
        venue = await self.session.get(Venue, venue_id)
        assert venue is not None  # FK
        await record(
            self.session,
            who,
            action,
            "counter_devices",
            f"{venue.venue_code}/counter",
            before=before,
            after=after,
        )

    # --- phone side ------------------------------------------------------------------

    async def pair(self, raw_token: str, *, who: Actor) -> PairedDevice:
        """`who` is the phone's request; once paired, the entries name the counter as actor."""
        token = await self.tokens.consume(
            raw_token, (TokenType.DEVICE_PAIRING,), SubjectType.VENUE_MEMBER
        )
        member = (
            await active_venue_member(self.session, token.venue_member_id)
            if token.venue_member_id
            else None
        )
        counter = await self._active(member.venue_id, for_update=True) if member else None
        if member is None or counter is None:
            raise TokenInvalidException()

        now = datetime.now(UTC)
        device_token = new_token()
        counter.token_hash = hash_token(device_token)
        # A fresh secret every pairing: a replaced phone's codes stop being valid.
        counter.totp_secret_enc = crypto.encrypt(new_totp_secret())
        counter.paired_by_member_id = member.id
        counter.paired_at = now
        counter.last_seen_at = now
        counter.status = CounterStatus.ACTIVE

        venue = await self.session.get(Venue, counter.venue_id)
        assert venue is not None  # FK
        went_live = venue.status == VenueStatus.SIGNED
        if went_live:
            venue.status = VenueStatus.COUNTER_LIVE  # the first pairing puts the venue live
            if venue.live_at is None:
                venue.live_at = now
        await self.session.flush()
        phone = who.acting_as(ActorType.DEVICE, counter.id)
        await self._record(phone, venue.id, "counter.paired")
        if went_live:
            await record(
                self.session,
                phone,
                "venue.status_changed",
                "venues",
                venue.venue_code,
                before={"status": VenueStatus.SIGNED},
                after={"status": venue.status},
            )
        await self.session.refresh(counter)
        await self.session.refresh(venue)
        return PairedDevice(counter=counter, venue=venue, device_token=device_token)

    async def device(self, raw_device_token: str) -> tuple[CounterDevice, Venue] | None:
        """The paired counter and its venue, or None if the token is unknown or removed."""
        row = (
            await self.session.execute(
                select(CounterDevice, Venue)
                .join(Venue, Venue.id == CounterDevice.venue_id)
                .where(
                    CounterDevice.token_hash == hash_token(raw_device_token),
                    CounterDevice.status == CounterStatus.ACTIVE,
                    Venue.deleted_at.is_(None),
                )
            )
        ).one_or_none()
        return (row[0], row[1]) if row else None

    async def heartbeat(self, counter: CounterDevice) -> None:
        now = datetime.now(UTC)
        if counter.last_seen_at is None or now - counter.last_seen_at >= HEARTBEAT_EVERY:
            counter.last_seen_at = now
            await self.session.flush()

    @staticmethod
    def display_config(counter: CounterDevice, venue: Venue) -> DisplayConfigOut:
        try:
            secret = crypto.decrypt(counter.totp_secret_enc)
        except crypto.DecryptionError as exc:
            # As in scans/service.py: scans at this counter are refused until it is paired again.
            logger.error(
                "Counter %s at venue %s has a secret this server can't decrypt; pair it again",
                counter.id,
                venue.venue_code,
            )
            raise DevicePairAgainException() from exc
        return DisplayConfigOut(
            counter_id=counter.id,
            counter_name=counter.label,
            venue=DisplayVenueOut(
                name=venue.name,
                venue_code=venue.venue_code,
                slug=venue.slug,
                scan_code=venue.scan_code,
            ),
            whatsapp_qr=_whatsapp_qr(venue),
            code_settings=CodeSettingsOut(
                secret=secret,
                code_changes_every_seconds=counter.code_interval_s,
            ),
        )

    async def _active(self, venue_id, *, for_update: bool = False) -> CounterDevice | None:
        query = select(CounterDevice).where(
            CounterDevice.venue_id == venue_id, CounterDevice.status != CounterStatus.REVOKED
        )
        return await self.session.scalar(query.with_for_update() if for_update else query)


def _whatsapp_qr(venue: Venue) -> DisplayScanOut | None:
    number = settings.WHATSAPP_PUBLIC_NUMBER
    if not number:
        return None
    return DisplayScanOut(
        whatsapp_number=number,
        message=scan_codes.SCAN_MESSAGE,
        whatsapp_link_template=scan_codes.scan_link_template(number, venue.scan_code),
        example_message=scan_codes.scan_text(venue.scan_code, "482913"),
    )
