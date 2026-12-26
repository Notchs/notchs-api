"""The admin panel's views. Customers appear by handle with only the last 4 digits of their
phone number: admin lists never show full numbers (CLAUDE.md, security rules)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import ClassVar, Self

from pydantic import Field, model_validator

from app.common.google_maps import GoogleMapsUrl
from app.common.schemas import BaseSchema, PaginatedResponse, RenamedFieldsSchema
from app.modules.auth.emails import Email
from app.modules.users.models import UserStatus
from app.modules.venue_insights.schemas import Range, ScanTotals
from app.modules.venues.schemas import Latitude, Longitude, VenueProfileOut


class OverviewOut(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {
        "as_of": "calculated_at",
        "customers_new_7d": "new_customers_last_7_days",
        "notchs_7d": "notchs_last_7_days",
    }

    # When these numbers were worked out.
    calculated_at: datetime
    venues_live: int
    venues_signed: int
    venues_paused: int
    applications_pending: int
    customers: int
    new_customers_last_7_days: int
    notchs_today: int
    notchs_last_7_days: int
    scans_refused_today: int


class AdminVenueRow(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"notchs_total": "total_notchs", "notchs_7d": "notchs_last_7_days"}

    venue_code: str
    name: str
    category: str
    area: str | None
    status: str
    joined_at: datetime
    counter_paired: bool
    counter_online: bool
    counter_last_seen_at: datetime | None
    total_notchs: int
    notchs_last_7_days: int
    # Scan attempts at this venue since midnight 6 days ago (India time), and how many were
    # refused: many refusals can mean a confused counter or someone trying codes.
    scans_last_7_days: int
    refused_scans_last_7_days: int
    # None: not located yet, so it can't show on the public map.
    latitude: Decimal | None
    longitude: Decimal | None


class AdminCounterOut(BaseSchema):
    """The venue's counter phone (venues/counters.py)."""

    label: str
    status: str
    paired: bool
    online: bool
    paired_at: datetime | None
    last_seen_at: datetime | None
    device_model: str | None
    app_version: str | None


class AdminVenueLoginOut(BaseSchema):
    """A login to the venue site, to help its owner get in. The phone number is never shown in
    full (team decision, 25 Dec 2026): only its last 4 digits."""

    name: str
    email: str
    phone_last_4: str
    role: str
    # invited (no password yet), active or disabled.
    status: str
    password_set: bool
    last_login_at: datetime | None
    created_at: datetime


class AdminVenueDetailOut(BaseSchema):
    """Everything about one venue for the team. `profile` is what the venue edits (and what
    `PATCH /admin/venues/{venue_code}` changes), the same as the venue's own `GET /venue/profile`.
    Every count comes from real Notchs."""

    profile: VenueProfileOut
    # Why it is paused or closed; for the team only.
    status_reason: str | None
    joined_at: datetime
    signed_at: datetime | None
    live_at: datetime | None
    closed_at: datetime | None
    # None: not located yet, so it can't show on the public map.
    latitude: Decimal | None
    longitude: Decimal | None
    founding_number: int | None
    free_until: date | None
    rewards_enabled: bool
    rewards_requested_at: datetime | None
    total_notchs: int
    notchs_last_7_days: int
    tags: list[str]
    menu_items: list[str]
    # The application it was approved from (APP-...), if any.
    application_code: str | None
    counter: AdminCounterOut | None
    logins: list[AdminVenueLoginOut]


class AdminScanRecord(BaseSchema):
    """One scan attempt at a venue, for the team. The customer appears by @handle only, never
    their phone number (team decision, 25 Dec 2026); venues see a guest number instead."""

    received_at: datetime
    # "verified", or why it was refused (scans.RejectReason), e.g. "already_today".
    scan_result: str
    notch_number: int | None
    # None when the customer has deleted their account.
    customer_handle: str | None
    code: str | None
    counter_name: str | None


class AdminScansOut(BaseSchema):
    """A venue's scan attempts over 7 or 30 days. `scan_totals` counts every attempt in the
    range, the same numbers the venue sees; `scans` lists the newest 500."""

    venue_code: str
    range: Range
    scan_totals: ScanTotals
    scans: list[AdminScanRecord]


class VenueLocationIn(BaseSchema):
    """Where a venue is: its Google Maps link (we read the pin) or the exact coordinates, not
    both. `area_id` can be sent with either, or on its own."""

    google_maps_url: GoogleMapsUrl | None = None
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    area_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_location(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        if self.google_maps_url is not None and self.latitude is not None:
            raise ValueError("Send the Google Maps link or the coordinates, not both")
        if self.google_maps_url is None and self.latitude is None and self.area_id is None:
            raise ValueError("Send a Google Maps link, coordinates or an area")
        return self


class VenueLocationOut(BaseSchema):
    venue_code: str
    latitude: Decimal | None
    longitude: Decimal | None
    area: str | None


class VenueStatusTarget(StrEnum):
    LIVE = "counter_live"
    PAUSED = "paused"
    CLOSED = "closed"


class VenueStatusIn(BaseSchema):
    status: VenueStatusTarget
    # Why it is paused or closed. Kept for the team, never shown publicly.
    reason: str | None = Field(None, min_length=3, max_length=200)


class AdminNotchRow(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"notch_no": "notch_number", "visit_no_at_venue": "visit_number_here"}

    venue_code: str
    venue_name: str
    notch_number: int
    customer_handle: str | None
    visit_date: date
    visited_at: datetime
    # This customer's 1st, 2nd... visit at the venue.
    visit_number_here: int
    status: str
    points: int


class RevokeIn(BaseSchema):
    reason: str = Field(min_length=3, max_length=200)


class AdminCustomerRow(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {
        "phone_last4": "phone_last_4_digits",
        "founding_member_no": "founding_member_number",
        "notchs": "total_notchs",
    }

    handle: str
    name: str | None
    # Last 4 digits only, e.g. "…3210".
    phone_last_4_digits: str
    city: str | None
    status: str
    founding_member_number: int | None
    total_notchs: int
    joined_at: datetime
    last_seen_at: datetime | None


class CustomerStatusTarget(StrEnum):
    ACTIVE = UserStatus.ACTIVE.value
    BLOCKED = UserStatus.BLOCKED.value


class CustomerStatusIn(BaseSchema):
    status: CustomerStatusTarget
    # Why they are blocked. Kept for the team, never shown to venues.
    reason: str | None = Field(None, min_length=3, max_length=200)


class CustomerDeleteIn(BaseSchema):
    # The customer's handle typed again, so the wrong account can't be deleted by a slip.
    confirm: str = Field(min_length=3, max_length=30)


class VenueLoginEmailIn(BaseSchema):
    """The owner's right email, when the one on the application was wrong."""

    email: Email


class VenueUnblockOut(BaseSchema):
    # False: there was no lock to lift.
    was_blocked: bool


class AdminRedemptionRow(BaseSchema):
    """One reward claim, for the team. The customer by @handle only, never their phone number,
    and never the 4-digit code: it is only for the counter (team decision, 26 Dec 2026)."""

    redemption_code: str
    claimed_at: datetime
    venue_code: str
    venue_name: str
    reward_code: str
    reward_name: str
    # None once the customer has deleted their account.
    customer_handle: str | None
    points: int
    # waiting, given, rejected, expired or cancelled. A waiting code past its 10 minutes is
    # already "expired" here, as everywhere else.
    status: str
    # stock, person, changed_mind or other; only when rejected.
    reject_reason: str | None
    # When it was given, refused, cancelled or ran out. None while waiting.
    closed_at: datetime | None


class RedemptionTotals(BaseSchema):
    """Counted from real claims in the range (and the venue or customer filter, if any)."""

    claimed: int
    waiting: int
    given: int
    rejected: int
    # Refusals by reason, e.g. {"person": 2, "stock": 1}.
    rejected_by_reason: dict[str, int]
    expired: int
    cancelled: int
    points_given: int
    # What the rewards handed over cost the venues, from each reward's rupee cost. Rewards
    # with no cost entered are counted in given_without_cost instead.
    cost_rupees_given: int
    given_without_cost: int


class AdminRedemptionsOut(PaginatedResponse[AdminRedemptionRow]):
    """A page of claims, newest first, with the totals for every claim matching the filters
    (except the result filter, so the split stays visible)."""

    since: date
    until: date
    totals: RedemptionTotals


class RedemptionWarning(BaseSchema):
    # shared_codes: many refusals for "a different person"; many_expired: many codes ran out.
    kind: str
    count: int
    message: str


class AdminVenueRedemptionsOut(BaseSchema):
    """A venue's claims over the last 30 days (India time), for its admin page."""

    venue_code: str
    since: date
    until: date
    totals: RedemptionTotals
    warnings: list[RedemptionWarning]
