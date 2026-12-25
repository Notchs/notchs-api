"""Rewards at each place: what venues send and see, and what the Notchs team reviews.

Venues never see who a customer is: the numbers here are totals only.
"""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.common.schemas import BaseSchema, PublicCode
from app.modules.rewards.models import (
    MAX_COST_RUPEES,
    MAX_DAILY_LIMIT,
    MAX_NAME_LENGTH,
    MAX_NOTE_LENGTH,
    POINTS_PER_VISIT,
    RedemptionRejectReason,
    RedemptionStatus,
    RewardStatus,
)

FREE = "Free "
MIN_ITEM_LENGTH = 2

PointsNeeded = Literal[30, 50, 80, 100, 150]


def visits_needed(points: int) -> int:
    return -(-points // POINTS_PER_VISIT)


# --- venue ----------------------------------------------------------------------------------


class RewardIn(BaseSchema):
    """A suggestion for the Notchs team, or a turned-down one sent again."""

    # The free item: "Cold Coffee" or "Free Cold Coffee" both become "Free Cold Coffee".
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    points_needed: PointsNeeded
    # What one costs the venue, in rupees. Optional.
    cost_rupees: Annotated[int, Field(ge=0, le=MAX_COST_RUPEES)] | None = None
    # Claims stop for the day once reached. Optional: no limit.
    daily_limit: Annotated[int, Field(ge=1, le=MAX_DAILY_LIMIT)] | None = None
    # For the Notchs team, e.g. "only before 6 PM".
    note: str | None = Field(default=None, max_length=MAX_NOTE_LENGTH)

    @field_validator("name")
    @classmethod
    def _free_item(cls, value: str) -> str:
        words = value.split()
        if words and words[0].lower() == FREE.strip().lower():
            words = words[1:]
        item = " ".join(words)
        if len(item) < MIN_ITEM_LENGTH:
            raise ValueError("Name the item customers will get.")
        name = FREE + item
        if len(name) > MAX_NAME_LENGTH:
            raise ValueError(f"Keep the name under {MAX_NAME_LENGTH} characters.")
        return name

    @field_validator("note")
    @classmethod
    def _empty_note_is_none(cls, value: str | None) -> str | None:
        return value or None


class RewardSwitchIn(BaseSchema):
    is_on: bool


class RewardOut(BaseSchema):
    reward_code: PublicCode
    name: str
    points_needed: int
    # Counted Notchs it takes: 50 points = 5 visits.
    visits_needed: int
    cost_rupees: int | None
    daily_limit: int | None
    note: str | None
    status: RewardStatus
    # Customers can claim it now. Only a live reward can be on.
    is_on: bool
    given_this_month: int
    # When the venue last switched it on or off.
    switched_at: datetime | None
    # When it was sent for approval (or sent again).
    sent_at: datetime
    reviewed_at: datetime | None
    # Why the Notchs team turned it down. Null unless rejected.
    review_note: str | None


class RewardRules(BaseSchema):
    points_per_visit: int = POINTS_PER_VISIT
    # A customer's visits to one place count once a day (India time).
    counted_visits_per_day: int = 1


class RewardsMonthOut(BaseSchema):
    """This month so far (India time), at this venue only."""

    visits: int
    rewards_given: int
    points_spent: int
    points_earned: int


class VenueRewardsOut(BaseSchema):
    # False until the Notchs team switches rewards on for the venue.
    rewards_enabled: bool
    # When the venue asked for early access. Null if it hasn't.
    access_requested_at: datetime | None
    month: str  # "2026-12"
    month_name: str  # "December"
    rules: RewardRules
    this_month: RewardsMonthOut
    # Unspent points customers have here, all together.
    points_customers_hold: int
    # Customers 10 points or less away from their next reward that is switched on.
    customers_close_to_reward: int
    # Newest sent first.
    rewards: list[RewardOut]


class AccessRequestOut(BaseSchema):
    rewards_enabled: bool
    access_requested_at: datetime | None


# --- admin ----------------------------------------------------------------------------------


class AdminRewardOut(RewardOut):
    venue_code: PublicCode
    venue_name: str
    # Whether customers of this venue can see rewards at all.
    venue_rewards_enabled: bool


class TurnDownIn(BaseSchema):
    # Shown to the venue: say what would be approved instead.
    review_note: str = Field(min_length=1, max_length=MAX_NOTE_LENGTH)


class AccessRequestRow(BaseSchema):
    venue_code: PublicCode
    venue_name: str
    venue_status: str
    access_requested_at: datetime


class VenueRewardsSwitchIn(BaseSchema):
    rewards_enabled: bool


class VenueRewardsStateOut(BaseSchema):
    venue_code: PublicCode
    venue_name: str
    rewards_enabled: bool
    access_requested_at: datetime | None


# --- claims and codes -------------------------------------------------------------------------


class RedemptionOut(BaseSchema):
    """A claim as the counter sees it. Never who the customer is."""

    redemption_code: PublicCode
    code: str
    guest_number: int  # Guest #12, as in venue insights
    reward_code: PublicCode
    reward_name: str
    points: int
    status: RedemptionStatus
    claimed_at: datetime
    expires_at: datetime
    visit_number_here: int
    customer_since: date
    # Their points here before this claim, and after it if given.
    balance_before: int
    balance_after: int
    reject_reason: RedemptionRejectReason | None
    # When it was given, rejected, ran out or was cancelled.
    closed_at: datetime | None


class VenueRedemptionsOut(BaseSchema):
    # Today's claims (India time), newest first.
    redemptions: list[RedemptionOut]
    waiting_count: int


class CodeCheckIn(BaseSchema):
    code: str = Field(pattern=r"^[0-9]{4}$")


class CodeCheckOut(BaseSchema):
    # valid: hand it over after give. expired: ran out today, the points went back.
    # unknown: no such code working at this place.
    result: Literal["valid", "expired", "unknown"]
    redemption: RedemptionOut | None = None


class RejectIn(BaseSchema):
    reason: RedemptionRejectReason


class MyRedemptionOut(BaseSchema):
    """A customer's own claim: the code to show at the counter, and what happened."""

    redemption_code: PublicCode
    code: str
    reward_code: PublicCode
    reward_name: str
    venue_code: PublicCode
    venue_name: str
    points: int
    status: RedemptionStatus
    claimed_at: datetime
    expires_at: datetime
    reject_reason: RedemptionRejectReason | None
    closed_at: datetime | None


# --- the customer's rewards page --------------------------------------------------------------


class PlaceRewardOut(BaseSchema):
    reward_code: PublicCode
    name: str
    points_needed: int
    # The place switched it off for now.
    is_paused: bool
    # Their points here cover it and it isn't paused.
    is_ready: bool
    # Counted Notchs still needed here: 0 when ready.
    visits_to_go: int
    # Ready, and claimable right now: the place is live with rewards on and they have a Notch
    # here today. Claim at the counter.
    can_claim: bool


class MyPlaceOut(BaseSchema):
    venue_code: PublicCode
    venue_name: str
    area_name: str | None
    category: str
    # Their counted Notchs here.
    visits: int
    # Points they can spend here: never below zero.
    points: int
    # False while the place is paused or has closed: the points stay safe.
    on_notchs: bool
    rewards_enabled: bool
    notched_today: bool
    # Approved rewards here, cheapest first (empty while rewards are off here).
    rewards: list[PlaceRewardOut]
    # The best reward they can have now, and the next one their points don't cover yet.
    ready_reward: PlaceRewardOut | None
    next_reward: PlaceRewardOut | None
    # A code they claimed here that still works.
    waiting: MyRedemptionOut | None


class MyRewardsOut(BaseSchema):
    points_per_visit: int = POINTS_PER_VISIT
    # Places with a reward ready for them (on Notchs, rewards on).
    ready_count: int
    # Ready ones first, then most points.
    places: list[MyPlaceOut]


class RewardHistoryOut(MyRedemptionOut):
    # given: the points were spent. returned: rejected, expired or cancelled, points back.
    result: Literal["given", "returned"]
