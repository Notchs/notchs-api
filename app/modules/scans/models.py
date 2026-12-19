"""Scan sessions, the visits they become, and the points visits earn (spec sheet tables).

    scan_sessions   every scan (one per inbound WhatsApp message): verified or rejected, and why
    visits          one verified Notch: a customer at a venue on an IST day (one per day)
    points_ledger   every point given, with the reason; the source of truth for ranks

whatsapp message -> scan_session -> visit (visits.scan_session_id). An approved bill-photo claim
(claims module) is a scan session for the photo's message, with no code.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Entity, InsertOnlyEntity, in_values
from app.modules.venues.models import VenueCategory


class VisitStatus(StrEnum):
    VALID = "valid"
    REVOKED = "revoked"  # found to be fraud: no longer counts


class VerificationLevel(StrEnum):
    BASIC = "basic"  # the live code from the counter phone
    VERIFIED = "verified"  # an admin checked a bill photo (claims module)


class PointsReason(StrEnum):
    VISIT = "visit"  # every counted visit; the niche sets how much (niches.py)
    NEW_VENUE = "new_venue"  # +2, the first visit to a venue
    EVERY_THIRD_VISIT = "every_third_visit"  # +2, the 3rd, 6th, 9th... visit to the same venue
    ADJUSTMENT = "adjustment"  # an admin's correction (may be negative)


class ScanStatus(StrEnum):
    VERIFIED = "verified"  # became a visit
    REJECTED = "rejected"  # see reject_reason


class RejectReason(StrEnum):
    UNKNOWN_VENUE = "unknown_venue"  # no venue has this scan code
    # Not live (paused, closed, no counter phone), or its counter's secret can't be decrypted.
    VENUE_UNAVAILABLE = "venue_unavailable"
    WRONG_CODE = "wrong_code"
    EXPIRED_CODE = "expired_code"  # a real code, but too old
    CODE_USED = "code_used"  # this code was used by too many people
    ALREADY_TODAY = "already_today"  # one stamp per venue per day
    DAILY_LIMIT = "daily_limit"  # already notched in this niche today (another venue)
    BLOCKED_CUSTOMER = "blocked_customer"
    # Too many wrong live codes in a short time (scans/service.py): someone guessing codes.
    TOO_MANY_ATTEMPTS = "too_many_attempts"


class ScanSource(StrEnum):
    CODE = "code"  # the pre-typed message from the counter's QR
    BILL_CLAIM = "bill_claim"  # an approved bill-photo claim (claims module), no code


class ScanSession(InsertOnlyEntity):
    """One scan: the pre-typed message a customer sent from a venue's QR. Never holds a phone
    number. Checked in one go, so it is verified or rejected right away (no `received` state)."""

    __tablename__ = "scan_sessions"
    __table_args__ = (
        CheckConstraint(in_values("status", ScanStatus), name="status_valid"),
        CheckConstraint(in_values("reject_reason", RejectReason), name="reject_reason_valid"),
        # A reason exactly when rejected.
        CheckConstraint(
            "(status = 'rejected') = (reject_reason IS NOT NULL)",
            name="reject_reason_when_rejected",
        ),
        CheckConstraint(in_values("source", ScanSource), name="source_valid"),
        CheckConstraint("code_age_s >= 0", name="code_age_non_negative"),
        # Insights (busy hours) and abuse checks read by venue or customer and time.
        Index("ix_scan_sessions_venue_created_at", "venue_id", "created_at"),
        Index("ix_scan_sessions_user_created_at", "user_id", "created_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    # Null when the code matched no venue.
    venue_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("venues.id", ondelete="RESTRICT"))
    # Which counter phone showed the code.
    counter_device_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("counter_devices.id", ondelete="SET NULL")
    )
    # The message that started it: one scan session per message (Meta redeliveries included).
    inbound_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("whatsapp_messages.id", ondelete="RESTRICT"), unique=True
    )
    # What the customer sent, uppercased (may not be a real venue's code).
    scan_code: Mapped[str | None] = mapped_column(String(10))
    # The live code they sent (6 digits).
    code_submitted: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(10), index=True)
    reject_reason: Mapped[str | None] = mapped_column(String(20))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(
        String(12), default=ScanSource.CODE, server_default=ScanSource.CODE.value
    )
    # How old the live code was when it arrived, in seconds (null without a usable code): real
    # data for choosing how long a code stays valid.
    code_age_s: Mapped[int | None] = mapped_column(Integer)


class Visit(Entity):
    __tablename__ = "visits"
    __table_args__ = (
        # One counted visit per customer per venue per IST day: the final guard when two
        # messages arrive at once.
        UniqueConstraint("user_id", "venue_id", "visit_date", name="uq_visits_user_venue_day"),
        UniqueConstraint("venue_id", "notch_no", name="uq_visits_venue_notch_no"),
        CheckConstraint(in_values("status", VisitStatus), name="status_valid"),
        CheckConstraint(
            in_values("verification_level", VerificationLevel), name="verification_level_valid"
        ),
        CheckConstraint("notch_no > 0", name="notch_no_positive"),
        CheckConstraint("visit_no_at_venue > 0", name="visit_no_at_venue_positive"),
        CheckConstraint(in_values("niche", VenueCategory), name="niche_valid"),
        # A removed Notch always says why (removals before 0012: "Not recorded (before
        # migration 0012)"). The date and admin are empty for those old removals.
        CheckConstraint(
            "(status = 'revoked') = (revoked_reason IS NOT NULL)",
            name="revoked_reason_when_revoked",
        ),
        CheckConstraint(
            "status = 'revoked' OR (revoked_at IS NULL AND revoked_by_admin_id IS NULL)",
            name="revoked_at_only_when_revoked",
        ),
        Index("ix_visits_venue_visited_at", "venue_id", "visited_at"),
        Index("ix_visits_user_visited_at", "user_id", "visited_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    venue_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("venues.id", ondelete="RESTRICT"))
    # The verified scan this visit came from; one visit per scan session.
    scan_session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scan_sessions.id", ondelete="RESTRICT"), unique=True
    )
    # The day in India (Asia/Kolkata), where "one per day" is counted.
    visit_date: Mapped[date] = mapped_column(Date)
    visited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The venue's running number: "Notch #0145".
    notch_no: Mapped[int] = mapped_column(Integer)
    # This customer's 1st, 2nd... visit here (the venue sees this, never the phone number).
    visit_no_at_venue: Mapped[int] = mapped_column(Integer)
    # The live code's time slot (TOTP), to stop one code being used by many people. Null for a
    # visit from an approved bill-photo claim (no code).
    code_slot: Mapped[int | None] = mapped_column(BigInteger)
    verification_level: Mapped[str] = mapped_column(
        String(10), default=VerificationLevel.BASIC, server_default=VerificationLevel.BASIC.value
    )
    status: Mapped[str] = mapped_column(
        String(10), default=VisitStatus.VALID, server_default=VisitStatus.VALID.value
    )
    # The niche (the venue category, scans/niches.py) at the time of the visit, so a later
    # change of the venue's category never moves old visits. The daily niche limit reads this.
    niche: Mapped[str] = mapped_column(String(12))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[str | None] = mapped_column(String(255))
    revoked_by_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL")
    )


class PointsEntry(InsertOnlyEntity):
    """`points_ledger`. Never edited: a correction is a new `adjustment` row."""

    __tablename__ = "points_ledger"
    __table_args__ = (
        CheckConstraint(in_values("reason", PointsReason), name="reason_valid"),
        Index("ix_points_ledger_user_created_at", "user_id", "created_at"),
        # A visit earns each kind of points once, even if two messages race.
        Index(
            "uq_points_ledger_visit_reason",
            "visit_id",
            "reason",
            unique=True,
            postgresql_where=text("visit_id IS NOT NULL"),
        ),
        # A correction always says why; other rows carry no note or admin.
        CheckConstraint("(reason = 'adjustment') = (note IS NOT NULL)", name="note_on_adjustments"),
        CheckConstraint(
            "reason = 'adjustment' OR admin_user_id IS NULL", name="admin_only_on_adjustments"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    # Null for adjustments not tied to a visit.
    visit_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("visits.id", ondelete="RESTRICT"), index=True
    )
    reason: Mapped[str] = mapped_column(String(20))
    points: Mapped[int] = mapped_column(Integer)
    # Adjustments: who made it and why.
    admin_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(String(255))
    # The city these points count for, fixed when given (the venue's city, or the customer's
    # home city for an adjustment). Leaderboards read it.
    city_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("cities.id", ondelete="SET NULL"), index=True
    )
