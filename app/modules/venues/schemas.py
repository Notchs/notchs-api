import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, ClassVar, Literal, Self

from pydantic import (
    AfterValidator,
    AliasChoices,
    BeforeValidator,
    Field,
    StringConstraints,
    model_validator,
)

from app.common.schemas import BaseSchema, EntitySchema, PublicCode, RenamedFieldsSchema
from app.modules.locations.models import SLUG_REGEX
from app.modules.users.models import INSTAGRAM_REGEX
from app.modules.venues.amenities import AMENITIES
from app.modules.venues.founding import DEFAULT_FOUNDING_SPOTS, FOUNDING_SPOTS
from app.modules.venues.models import (
    DEFAULT_FIRST_NOTCH_SPOTS,
    DEFAULT_GEOFENCE_RADIUS_M,
    VenueCategory,
    VenueStatus,
)
from app.modules.venues.scan_codes import SCAN_CODE_REGEX, normalize_scan_code

# The highest founding number any kind of place can have (venues/founding.py).
MAX_FOUNDING_NO = max([DEFAULT_FOUNDING_SPOTS, *FOUNDING_SPOTS.values()])

Day = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
ClockTime = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
TimeRange = tuple[ClockTime, ClockTime]
MAX_RANGES_PER_DAY = 4
# Columns that are NOT NULL: a partial update may leave them out but not send null.
NOT_NULL_ON_UPDATE = (
    "name",
    "slug",
    "scan_code",
    "category",
    "geofence_radius_m",
    "first_notch_spots",
)


def _check_opening_hours(value: dict[Day, list[TimeRange]]) -> dict[Day, list[TimeRange]]:
    for day, ranges in value.items():
        if len(ranges) > MAX_RANGES_PER_DAY:
            raise ValueError(f"{day}: at most {MAX_RANGES_PER_DAY} time ranges per day")
        for opens, closes in ranges:
            # closes < opens is allowed: it means the venue closes after midnight.
            if opens == closes:
                raise ValueError(f"{day}: opening and closing time are the same ({opens})")
    return value


# {"mon": [["08:00", "23:00"]], "tue": []} in IST. A missing or empty day means closed.
OpeningHours = Annotated[dict[Day, list[TimeRange]], AfterValidator(_check_opening_hours)]

Slug = Annotated[str, StringConstraints(pattern=SLUG_REGEX, max_length=120)]
# KAHWA, KAAFI2: 3-10 capital letters and digits, starting with a letter. Any case accepted.
ScanCode = Annotated[
    str,
    BeforeValidator(lambda v: normalize_scan_code(v) if isinstance(v, str) else v),
    StringConstraints(pattern=SCAN_CODE_REGEX),
]
Latitude = Annotated[Decimal, Field(ge=-90, le=90, max_digits=9, decimal_places=6)]
Longitude = Annotated[Decimal, Field(ge=-180, le=180, max_digits=9, decimal_places=6)]


class VenueCreate(BaseSchema):
    city_id: uuid.UUID
    area_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    # Generated from the name when left out.
    slug: Slug | None = None
    scan_code: ScanCode | None = None
    category: VenueCategory
    address: str | None = None
    landmark: str | None = Field(None, max_length=120)
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    geofence_radius_m: int = Field(DEFAULT_GEOFENCE_RADIUS_M, gt=0)
    description: str | None = Field(None, max_length=160)
    photo_s3_key: str | None = Field(None, max_length=255)
    opening_hours: OpeningHours | None = None
    founding_venue_no: int | None = Field(
        None, ge=1, le=max(FOUNDING_SPOTS.values(), default=DEFAULT_FOUNDING_SPOTS)
    )
    first_notch_spots: int = Field(DEFAULT_FIRST_NOTCH_SPOTS, ge=0)
    free_until: date | None = None
    monthly_fee_paise: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def _coordinates_come_in_pairs(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        return self


class VenueUpdate(BaseSchema):
    """Partial update: only the fields that are sent change. The city cannot be changed."""

    area_id: uuid.UUID | None = None
    name: str | None = Field(None, min_length=1, max_length=120)
    slug: Slug | None = None
    scan_code: ScanCode | None = None
    category: VenueCategory | None = None
    address: str | None = None
    landmark: str | None = Field(None, max_length=120)
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    geofence_radius_m: int | None = Field(None, gt=0)
    description: str | None = Field(None, max_length=160)
    photo_s3_key: str | None = Field(None, max_length=255)
    opening_hours: OpeningHours | None = None
    founding_venue_no: int | None = Field(
        None, ge=1, le=max(FOUNDING_SPOTS.values(), default=DEFAULT_FOUNDING_SPOTS)
    )
    first_notch_spots: int | None = Field(None, ge=0)
    free_until: date | None = None
    monthly_fee_paise: int | None = Field(None, ge=0)

    @model_validator(mode="after")
    def _check_nulls_and_coordinates(self) -> Self:
        sent = self.model_fields_set
        for field in NOT_NULL_ON_UPDATE:
            if field in sent and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        if {"latitude", "longitude"} & sent and (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be changed together")
        return self


class VenueStatusUpdate(BaseSchema):
    status: VenueStatus


class VenueOut(EntitySchema):
    """Full venue, for admins and the venue's own dashboard."""

    venue_code: PublicCode
    scan_code: str
    city_id: uuid.UUID
    area_id: uuid.UUID | None
    name: str
    slug: str
    category: VenueCategory
    address: str | None
    landmark: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    geofence_radius_m: int
    description: str | None
    photo_s3_key: str | None
    opening_hours: OpeningHours | None
    status: VenueStatus
    founding_venue_no: int | None
    first_notch_spots: int
    free_until: date | None
    monthly_fee_paise: int | None
    signed_by_admin_id: uuid.UUID | None
    deleted_at: datetime | None = None


class VenuePublicOut(BaseSchema):
    """What anyone may see on the venue page. No billing or internal fields."""

    venue_code: PublicCode
    name: str
    slug: str
    category: VenueCategory
    address: str | None
    landmark: str | None
    latitude: Decimal | None
    longitude: Decimal | None
    description: str | None
    photo_s3_key: str | None
    opening_hours: OpeningHours | None
    founding_venue_no: int | None


class VenueProfileOut(RenamedFieldsSchema):
    """The owner's own place (venues/profile.py)."""

    OLD_NAMES: ClassVar = {
        "niche": "category_name",
        "description": "tagline",
        "about": "full_description",
    }

    venue_code: str
    name: str
    category: VenueCategory
    # "café", "theatre"...
    category_name: str
    scan_code: str
    status: VenueStatus
    city: str
    area_id: uuid.UUID | None
    area: str | None
    address: str | None
    landmark: str | None
    tagline: str | None  # one line
    full_description: str | None
    menu_url: str | None
    website_url: str | None
    instagram_handle: str | None
    contact_phone: str | None
    amenities: list[str]
    visible_on_discover: bool
    opening_hours: dict[str, list[list[str]]] | None
    # What the form offers: the areas of its city, and the amenities to pick from.
    area_options: list[AreaOption]
    amenity_options: list[str]


class AreaOption(BaseSchema):
    id: uuid.UUID
    name: str


def _web_link(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if not re.fullmatch(r"https?://[^\s]{3,}", value, flags=re.IGNORECASE):
        raise ValueError("Enter a full link starting with https://")
    return value


def _instagram(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip().removeprefix("@").lower()
    if not re.fullmatch(INSTAGRAM_REGEX, value):
        raise ValueError("Instagram usernames use letters, numbers, dots and underscores")
    return value


def _amenities(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    unknown = [item for item in value if item not in AMENITIES]
    if unknown:
        raise ValueError(f"Not an amenity Notchs offers: {', '.join(unknown)}")
    return [item for item in AMENITIES if item in value]  # in the usual order, once each


WebLink = Annotated[str | None, Field(max_length=300), AfterValidator(_web_link)]


class VenueProfileUpdate(BaseSchema):
    """What the owner may change. Kind of place, scan code and anything billing are not here."""

    name: str | None = Field(None, min_length=2, max_length=120)
    tagline: str | None = Field(
        None, max_length=160, validation_alias=AliasChoices("tagline", "description")
    )
    address: str | None = Field(None, max_length=300)
    landmark: str | None = Field(None, max_length=120)
    area_id: uuid.UUID | None = None
    opening_hours: OpeningHours | None = None
    full_description: str | None = Field(
        None, max_length=1000, validation_alias=AliasChoices("full_description", "about")
    )
    menu_url: WebLink = None
    website_url: WebLink = None
    instagram_handle: Annotated[str | None, Field(max_length=31), AfterValidator(_instagram)] = None
    contact_phone: str | None = Field(None, pattern=r"^[0-9+() -]{6,20}$")
    amenities: Annotated[list[str] | None, AfterValidator(_amenities)] = None
    visible_on_discover: bool | None = None

    @model_validator(mode="after")
    def _not_null(self) -> Self:
        for field in ("name", "visible_on_discover"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} can't be empty")
        return self


class VenueBillingOut(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"founding_no": "founding_number", "niche": "category_name"}

    # Nothing is charged during the free months; the subscription amount isn't decided yet.
    amount_due_paise: int
    free_months: int
    # This place's founding number within its kind, or None if the spots were gone.
    founding_number: int | None
    founding_spots: int
    founding_spots_left: int
    founding_discount_percent: int
    category_name: str


class VenueRoleOut(BaseSchema):
    # "owner" (Phase 2 adds "manager").
    role: str
    name: str
    # Venue logins with this role that aren't turned off, across every venue.
    member_count: int
    # "module.action" keys, e.g. "counter_phone.delete".
    permissions: list[str]
