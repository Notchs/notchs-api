"""Rewards at each place: free items a venue offers for points earned there (team decisions,
21 Dec 2026).

    rewards     what a venue offers, e.g. "Free Cold Coffee" for 50 points. The venue suggests
                it, the Notchs team approves or turns it down, and the venue switches an
                approved one on and off. Nothing is deleted.
    reward_redemptions
                one claim: the customer taps Claim, their points are locked and they get a
                4-digit code for 10 minutes. Staff type it in and give the item (the points are
                spent) or reject it (the points come back). Unused, it expires and the points
                come back.

Points at a place are worked out from real rows, never stored: 10 for each counted Notch there,
less the points of given rewards and of codes still waiting there. They can be spent only at
that place, and spending never touches `points_ledger`, City XP or ranks. Separate from the
monthly reward (passport/rewards.py).
"""

import uuid
from datetime import date, datetime, timedelta
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Entity, in_values, public_code_column

# 10 points for each counted Notch at the place (visits count once a day).
POINTS_PER_VISIT = 10
# What a venue may ask for (the website's options). 30 points = 3 visits at least.
POINTS_OPTIONS = (30, 50, 80, 100, 150)
MAX_NAME_LENGTH = 60
MAX_NOTE_LENGTH = 300
MAX_COST_RUPEES = 99_999
MAX_DAILY_LIMIT = 9_999
# Suggestions a venue may have waiting for the team at once.
MAX_PENDING = 5
# A claimed reward's code: 4 digits, read out at the counter, working for 10 minutes.
CODE_LENGTH = 4
CODE_LIFETIME = timedelta(minutes=10)


class RewardStatus(StrEnum):
    PENDING = "pending"  # waiting for the Notchs team
    LIVE = "live"  # approved; the venue switches it on or off
    REJECTED = "rejected"  # turned down, with a note; the venue may edit it and send it again


class RedemptionStatus(StrEnum):
    WAITING = "waiting"  # the code works until expires_at; its points are locked
    GIVEN = "given"  # staff handed the item over; the points are spent
    REJECTED = "rejected"  # staff refused it (reject_reason); the points came back
    EXPIRED = "expired"  # nobody used the code in time; the points came back
    CANCELLED = "cancelled"  # the team removed the customer's Notch there; the points came back


class RedemptionRejectReason(StrEnum):
    STOCK = "stock"  # out of stock
    PERSON = "person"  # a different person
    CHANGED_MIND = "changed_mind"  # the customer changed their mind
    OTHER = "other"


class Reward(Entity):
    __tablename__ = "rewards"
    __table_args__ = (
        CheckConstraint(in_values("status", RewardStatus), name="status_valid"),
        CheckConstraint(
            f"points_needed IN ({', '.join(str(p) for p in POINTS_OPTIONS)})",
            name="points_needed_valid",
        ),
        CheckConstraint(f"cost_rupees BETWEEN 0 AND {MAX_COST_RUPEES}", name="cost_rupees_range"),
        CheckConstraint(f"daily_limit BETWEEN 1 AND {MAX_DAILY_LIMIT}", name="daily_limit_range"),
        # Only an approved reward can be offered to customers.
        CheckConstraint("status = 'live' OR NOT is_on", name="on_only_when_live"),
        # A turned-down reward always says why.
        CheckConstraint(
            "(status = 'rejected') = (review_note IS NOT NULL)", name="review_note_when_rejected"
        ),
        Index("ix_rewards_venue_id_status", "venue_id", "status"),
    )

    reward_code: Mapped[str] = public_code_column("RWD")
    venue_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("venues.id", ondelete="RESTRICT"))
    # "Free Cold Coffee": always starts with "Free ".
    name: Mapped[str] = mapped_column(String(MAX_NAME_LENGTH))
    points_needed: Mapped[int] = mapped_column(Integer)
    # What one costs the venue, in rupees, if it said.
    cost_rupees: Mapped[int | None] = mapped_column(Integer)
    # Claims stop for the day once this many were claimed. None: no limit.
    daily_limit: Mapped[int | None] = mapped_column(Integer)
    # The venue's note for the Notchs team, e.g. "only before 6 PM".
    note: Mapped[str | None] = mapped_column(String(MAX_NOTE_LENGTH))
    status: Mapped[str] = mapped_column(
        String(10), default=RewardStatus.PENDING, server_default=RewardStatus.PENDING.value
    )
    is_on: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # When the venue last switched it on or off.
    switched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When it was sent for approval, or sent again after being turned down.
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL")
    )
    # Why the team turned it down. Shown to the venue.
    review_note: Mapped[str | None] = mapped_column(String(MAX_NOTE_LENGTH))


class Redemption(Entity):
    """`reward_redemptions`. A waiting code past `expires_at` already counts as expired
    everywhere; its row is moved to `expired` the next time the venue's codes are read."""

    __tablename__ = "reward_redemptions"
    __table_args__ = (
        CheckConstraint(in_values("status", RedemptionStatus), name="status_valid"),
        CheckConstraint(f"code ~ '^[0-9]{{{CODE_LENGTH}}}$'", name="code_format"),
        CheckConstraint("points > 0", name="points_positive"),
        CheckConstraint(
            "reject_reason IS NULL OR " + in_values("reject_reason", RedemptionRejectReason),
            name="reject_reason_valid",
        ),
        CheckConstraint(
            "(status = 'rejected') = (reject_reason IS NOT NULL)", name="reason_when_rejected"
        ),
        # Only a waiting code is open.
        CheckConstraint("(status = 'waiting') = (closed_at IS NULL)", name="closed_unless_waiting"),
        # One waiting code per customer per place.
        Index(
            "uq_reward_redemptions_waiting_customer",
            "user_id",
            "venue_id",
            unique=True,
            postgresql_where=text("status = 'waiting'"),
        ),
        # A code is unique among a place's waiting codes.
        Index(
            "uq_reward_redemptions_waiting_code",
            "venue_id",
            "code",
            unique=True,
            postgresql_where=text("status = 'waiting'"),
        ),
        Index("ix_reward_redemptions_venue_id_created_at", "venue_id", "created_at"),
        Index("ix_reward_redemptions_reward_id_created_at", "reward_id", "created_at"),
        Index("ix_reward_redemptions_user_id_venue_id", "user_id", "venue_id"),
    )

    redemption_code: Mapped[str] = public_code_column("RDM")
    venue_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("venues.id", ondelete="RESTRICT"))
    reward_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rewards.id", ondelete="RESTRICT"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    code: Mapped[str] = mapped_column(String(CODE_LENGTH))
    # The reward's points when claimed: what is locked, then spent or given back.
    points: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(
        String(10), default=RedemptionStatus.WAITING, server_default=RedemptionStatus.WAITING.value
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # What the counter sees, fixed when claimed. Never who the customer is.
    guest_number: Mapped[int] = mapped_column(Integer)  # as in venue insights: Guest #12
    visit_number_here: Mapped[int] = mapped_column(Integer)
    customer_since: Mapped[date] = mapped_column(Date)  # their first counted Notch here
    balance_before: Mapped[int] = mapped_column(Integer)  # their points here before this claim
    reject_reason: Mapped[str | None] = mapped_column(String(14))
    # When it stopped waiting: given, rejected, expired (its expiry time) or cancelled.
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The venue login that gave or rejected it.
    decided_by_member_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("venue_members.id", ondelete="SET NULL")
    )
