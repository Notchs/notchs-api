import uuid
from datetime import datetime
from typing import ClassVar, Literal

from pydantic import AliasChoices, Field

from app.common.schemas import BaseSchema, PublicCode, RenamedFieldsSchema


class CounterOut(RenamedFieldsSchema):
    """The venue's counter phone, for the owner's dashboard."""

    OLD_NAMES: ClassVar = {"label": "counter_name", "code_interval_s": "code_changes_every_seconds"}

    id: uuid.UUID
    counter_name: str
    paired: bool
    paired_at: datetime | None
    last_seen_at: datetime | None
    # Checked in within the last 2 minutes.
    online: bool
    code_changes_every_seconds: int


class PairingLinkOut(BaseSchema):
    """Open on the counter phone (or show as a QR the phone scans). Works once."""

    url: str
    expires_at: datetime


class CounterRenameIn(BaseSchema):
    counter_name: str = Field(
        min_length=1, max_length=40, validation_alias=AliasChoices("counter_name", "label")
    )


class DisplayVenueOut(BaseSchema):
    name: str
    venue_code: PublicCode
    slug: str
    scan_code: str


class DisplayScanOut(RenamedFieldsSchema):
    """What the QR on the counter phone opens: WhatsApp with the message pre-typed.

    Replace `{code}` in `whatsapp_link_template` with the live 6-digit code (made with
    `code_settings`) and draw the result as a QR; redraw it whenever the code changes.
    `example_message` shows the message a customer ends up sending.
    """

    OLD_NAMES: ClassVar = {
        "link_template": "whatsapp_link_template",
        "text_example": "example_message",
    }

    whatsapp_number: str
    message: str
    whatsapp_link_template: str
    example_message: str


class CodeSettingsOut(RenamedFieldsSchema):
    """What the phone needs to make the codes itself, offline (RFC 6238 TOTP)."""

    OLD_NAMES: ClassVar = {"interval_s": "code_changes_every_seconds"}

    secret: str  # base32
    digits: int = 6
    code_changes_every_seconds: int
    algorithm: Literal["SHA1"] = "SHA1"


class DisplayConfigOut(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {"label": "counter_name", "totp": "code_settings", "scan": "whatsapp_qr"}

    counter_id: uuid.UUID
    counter_name: str
    venue: DisplayVenueOut
    code_settings: CodeSettingsOut
    # None until WHATSAPP_PUBLIC_NUMBER is set (the display then can't show a scan QR).
    whatsapp_qr: DisplayScanOut | None
