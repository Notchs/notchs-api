"""The audit writer's safety net: personal data and secrets never reach the log."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from app.modules.audit.models import ActorType
from app.modules.audit.service import Actor, clean, is_forbidden_key
from app.modules.venues.models import VenueStatus


def test_personal_and_secret_keys_are_dropped() -> None:
    values = {
        "phone_e164": "+919876543210",
        "email": "a@b.in",
        "new_email": "c@d.in",
        "password": "x",
        "password_hash": "y",
        "refresh_token": "z",
        "otp": "123456",
        "code": "4821",
        "totp_secret_enc": "s",
        "cookie": "c",
        "status": "paused",
    }

    assert clean(values) == {"status": "paused"}


def test_public_codes_and_ordinary_fields_stay() -> None:
    values = {
        "venue_code": "VEN-AB12CD34",
        "reward": "RWD-1",
        "reject_code": "blurry",
        "points": 10,
    }

    assert clean(values) == values


def test_nested_values_are_cleaned_too() -> None:
    cleaned = clean({"owner": {"name": "Riya", "phone": "+919800000001"}, "list": [{"email": "x"}]})

    assert cleaned == {"owner": {"name": "Riya"}, "list": [{}]}


def test_values_become_plain_json() -> None:
    some_id = uuid.uuid4()
    cleaned = clean(
        {
            "status": VenueStatus.PAUSED,
            "at": datetime(2026, 12, 25, 10, 0, tzinfo=UTC),
            "day": date(2026, 12, 25),
            "latitude": Decimal("23.033863"),
            "area_id": some_id,
            "tags": ("a", "b"),
        }
    )

    assert cleaned == {
        "status": "paused",
        "at": "2026-12-25T10:00:00+00:00",
        "day": "2026-12-25",
        "latitude": "23.033863",
        "area_id": str(some_id),
        "tags": ["a", "b"],
    }


def test_nothing_stays_nothing() -> None:
    assert clean(None) is None
    assert clean({}) == {}


def test_forbidden_keys_ignore_case() -> None:
    assert is_forbidden_key("Phone_E164")
    assert is_forbidden_key("CODE")
    assert not is_forbidden_key("venue_code")


def test_acting_as_keeps_the_request() -> None:
    visitor = Actor(ActorType.PUBLIC, None, ip="203.0.113.7", request_id="abc12345")
    account = uuid.uuid4()

    who = visitor.acting_as(ActorType.ADMIN, account)

    assert (who.type, who.id, who.ip, who.request_id) == (
        ActorType.ADMIN,
        account,
        "203.0.113.7",
        "abc12345",
    )
