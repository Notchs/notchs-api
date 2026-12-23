"""What a venue sees about its own visits. Guests are numbers ("Guest #10"), never a person: no
name, phone number or handle. The one exception is an Instagram username the customer chose to
show to venues (team decision, Q35)."""

from datetime import date, datetime
from enum import StrEnum
from typing import ClassVar

from app.common.schemas import BaseSchema, RenamedFieldsSchema


class Range(StrEnum):
    WEEK = "7d"
    MONTH = "30d"

    @property
    def days(self) -> int:
        return 7 if self is Range.WEEK else 30


class Stage(StrEnum):
    FIRST_DAYS = "first_days"  # fewer than FIRST_DAYS_TARGET verified visits ever
    LIVE = "live"


class GuestType(StrEnum):
    NEW = "new"  # one visit
    RETURNING = "returning"  # 2 to 4 visits
    REGULAR = "regular"  # 5 or more visits
    AT_RISK = "at_risk"  # came back before, but not in the last 30 days


class DayCount(BaseSchema):
    day: date
    visits: int
    new_guests: int


class Activity(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"days": "daily_visits", "previous_days": "previous_daily_visits"}

    daily_visits: list[DayCount]
    # The range before, day by day, for the comparison line.
    previous_daily_visits: list[DayCount]
    visits: int
    visits_previous: int
    new_guests: int
    new_guests_previous: int
    unique_guests: int
    # Percent of this range's guests who had been here before; None with no guests.
    returning_rate: int | None
    returning_rate_previous: int | None


class CounterSnapshot(BaseSchema):
    paired: bool
    online: bool
    last_seen_at: datetime | None
    last_verified_visit_at: datetime | None


class FirstDays(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"target": "visits_target"}

    verified_visits: int
    visits_target: int


class ScanRecord(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {
        "outcome": "scan_result",
        "notch_no": "notch_number",
        "guest_no": "guest_number",
    }

    received_at: datetime
    # verified, or why it was refused (scans.RejectReason)
    scan_result: str
    notch_number: int | None
    # None when the person has never been notched here.
    guest_number: int | None
    code: str | None
    counter_name: str | None


class OverviewOut(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"as_of": "calculated_at"}

    calculated_at: datetime
    range: Range
    stage: Stage
    activity: Activity
    counter: CounterSnapshot
    first_days: FirstDays
    recent_scans: list[ScanRecord]


class ScanTotals(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"attempts": "total_scans"}

    total_scans: int
    verified: int
    # Refusals by reason (scans.RejectReason), e.g. {"already_today": 3}
    refused: dict[str, int]


class ScansOut(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"funnel": "scan_totals"}

    range: Range
    scan_totals: ScanTotals
    scans: list[ScanRecord]


class Guest(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {
        "guest_no": "guest_number",
        "segment": "guest_type",
        "average_gap_days": "average_days_between_visits",
    }

    guest_number: int
    guest_type: GuestType
    total_visits: int
    first_visit_at: datetime
    last_visit_at: datetime
    # None after one visit.
    average_days_between_visits: float | None
    # Days from the first counted visit to the second; None until they come back.
    days_to_second_visit: float | None
    # Oldest first, matching `month_labels`.
    visits_by_month: list[int]
    # The hour (IST, 0-23) they come most often.
    usual_hour: int
    instagram_handle: str | None


class GuestsSummary(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"at_risk": "not_seen_lately"}

    guests: int
    new: int
    returning: int
    regulars: int
    # Came back before, but not in the last 30 days (guest_type `at_risk`).
    not_seen_lately: int


class GuestsOut(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"as_of": "calculated_at"}

    calculated_at: datetime
    summary: GuestsSummary
    month_labels: list[str]
    guests: list[Guest]
