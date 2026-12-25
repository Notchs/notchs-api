"""The customer's invite card. Inviters and invitees appear by handle, never by number."""

from typing import ClassVar

from pydantic import AliasChoices, Field

from app.common.schemas import BaseSchema, RenamedFieldsSchema


class ReferralOut(RenamedFieldsSchema):
    OLD_NAMES: ClassVar = {
        "code": "invite_code",
        "link": "invite_link",
        "invited": "friends_invited",
        "rewarded": "friends_notched",
    }

    # Their handle: what friends type, and the `?ref=` in the link.
    invite_code: str
    invite_link: str
    star_points: int
    friends_invited: int
    # Invited friends who got their first Notch (each one is worth 50 Star Points).
    friends_notched: int
    invited_by: str | None
    # True while they can still add who invited them.
    can_add_inviter: bool


class InviterIn(BaseSchema):
    invite_code: str = Field(
        min_length=3, max_length=31, validation_alias=AliasChoices("invite_code", "code")
    )
