"""Request and response bodies for the "apply as a venue" form."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Self

from pydantic import AliasChoices, Field, model_validator

from app.common.google_maps import GoogleMapsUrl
from app.common.phone import Phone
from app.common.schemas import BaseSchema, EntitySchema, PublicCode, RenamedFieldsSchema
from app.modules.auth.emails import Email
from app.modules.venue_applications.models import ApplicationStatus
from app.modules.venues.models import VenueCategory
from app.modules.venues.schemas import Latitude, Longitude

MAX_NOTES_LENGTH = 1000


class ApplicationCreate(BaseSchema):
    """The application form. The email is not here: it comes from the verification token."""

    verification_token: str = Field(min_length=20, max_length=100)
    venue_name: str = Field(min_length=1, max_length=120)
    category: VenueCategory
    city_id: uuid.UUID
    google_maps_url: GoogleMapsUrl
    contact_name: str = Field(min_length=1, max_length=60)
    phone: Phone
    landmark: str | None = Field(None, max_length=120)
    latitude: Latitude | None = None
    longitude: Longitude | None = None
    notes: str | None = Field(None, max_length=MAX_NOTES_LENGTH)

    @model_validator(mode="after")
    def _coordinates_come_in_pairs(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        return self

    @model_validator(mode="after")
    def _blank_optional_text_is_none(self) -> Self:
        if self.landmark == "":
            self.landmark = None
        if self.notes == "":
            self.notes = None
        return self


class ApplicationCreated(BaseSchema):
    application_code: PublicCode


class ApplicationOut(RenamedFieldsSchema, EntitySchema):
    """One application, for the admin panel."""

    OLD_NAMES: ClassVar = {"phone_e164": "phone"}

    application_code: PublicCode
    status: ApplicationStatus
    venue_name: str
    category: VenueCategory
    city_id: uuid.UUID
    google_maps_url: str
    latitude: Decimal | None
    longitude: Decimal | None
    landmark: str | None
    contact_name: str
    email: str
    phone: str = Field(validation_alias=AliasChoices("phone", "phone_e164"))
    notes: str | None
    email_verified_at: datetime
    reviewed_by_admin_id: uuid.UUID | None
    reviewed_at: datetime | None
    rejection_reason: str | None
    venue_id: uuid.UUID | None


class ApproveIn(BaseSchema):
    """What the admin fills in on approval. The location defaults to the applicant's, if sent."""

    area_id: uuid.UUID | None = None
    address: str | None = Field(None, max_length=500)
    latitude: Latitude | None = None
    longitude: Longitude | None = None

    @model_validator(mode="after")
    def _coordinates_come_in_pairs(self) -> Self:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        return self


class ApprovedOut(BaseSchema):
    application: ApplicationOut
    venue_id: uuid.UUID
    venue_code: PublicCode
    venue_slug: str
    owner_email: str


class RejectIn(BaseSchema):
    reason: str | None = Field(None, max_length=255)
    # Email the applicant (with the reason, if given).
    notify: bool = True


class SendCodeIn(BaseSchema):
    email: Email
    turnstile_token: str = Field(default="", max_length=2048)


class VerifyCodeIn(BaseSchema):
    email: Email
    code: str = Field(pattern=r"^\s*[0-9]{6}\s*$")


class EmailVerifiedOut(BaseSchema):
    """Send this token with the form. It proves the email was verified and expires."""

    verification_token: str
    expires_in_seconds: int
