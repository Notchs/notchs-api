"""Rewards at each place: free items a venue offers for points earned there (team decisions,
21 Dec 2026).

    rewards     what a venue offers, e.g. "Free Cold Coffee" for 50 points. The venue suggests
                it, the Notchs team approves or turns it down, and the venue switches an
                approved one on and off. Nothing is deleted.

Points at a place are worked out from real rows, never stored: 10 for each counted Notch there.
They can be spent only at that place, and spending never touches `points_ledger`, City XP or
ranks. Separate from the monthly reward (passport/rewards.py).
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    false,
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


class RewardStatus(StrEnum):
    PENDING = "pending"  # waiting for the Notchs team
    LIVE = "live"  # approved; the venue switches it on or off
    REJECTED = "rejected"  # turned down, with a note; the venue may edit it and send it again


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
