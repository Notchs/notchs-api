"""Renamed response and request fields: the old names keep working next to the new ones."""

import pytest
from pydantic import ValidationError

import app.main  # noqa: F401  (loads every module's schemas)
from app.common.schemas import CustomResponse, RenamedFieldsSchema
from app.modules.passport.schemas import HomeOut, NextStepOut, Totals
from app.modules.referrals.schemas import InviterIn
from app.modules.venue_applications.schemas import ApplicationOut
from app.modules.venues.counter_schemas import CounterRenameIn
from app.modules.venues.schemas import VenueProfileUpdate


def renamed_schemas() -> list[type[RenamedFieldsSchema]]:
    found, waiting = set(), [RenamedFieldsSchema]
    while waiting:
        for schema in waiting.pop().__subclasses__():
            found.add(schema)
            waiting.append(schema)
    return sorted(found, key=lambda s: (s.__module__, s.__name__))


@pytest.mark.parametrize("schema", renamed_schemas(), ids=lambda s: s.__name__)
def test_every_old_name_points_to_a_real_field(schema: type[RenamedFieldsSchema]) -> None:
    assert schema.OLD_NAMES
    for old, new in schema.OLD_NAMES.items():
        assert new in schema.model_fields, new
        assert old not in schema.model_fields, old


def test_both_names_are_sent_also_inside_other_schemas() -> None:
    step = NextStepOut(
        venue_code="VEN-1",
        name="K",
        area=None,
        category="cafe",
        colour="blue",
        visits=3,
        regular_at=5,
    )
    home = HomeOut(month="2026-12", notchs_this_month=3, rank=None, next_step=step, unnotched=None)

    sent = CustomResponse[HomeOut](message="OK", data=home).model_dump(mode="json")

    assert sent["data"]["next_step"]["category"] == sent["data"]["next_step"]["niche"] == "cafe"
    assert Totals(total_notchs=2, places=1, points=20).model_dump() == {
        "total_notchs": 2,
        "notches": 2,
        "places": 1,
        "points": 20,
    }


def test_application_phone_is_read_from_its_column() -> None:
    assert ApplicationOut.OLD_NAMES == {"phone_e164": "phone"}
    field = ApplicationOut.model_fields["phone"]
    assert field.validation_alias.choices == ["phone", "phone_e164"]


@pytest.mark.parametrize(
    ("schema", "old", "new"),
    [
        (VenueProfileUpdate, "description", "tagline"),
        (VenueProfileUpdate, "about", "full_description"),
        (CounterRenameIn, "label", "counter_name"),
        (InviterIn, "code", "invite_code"),
    ],
)
def test_requests_take_both_names(schema, old: str, new: str) -> None:
    for name in (old, new):
        body = schema.model_validate({name: "Hello"})
        assert getattr(body, new) == "Hello"
        assert body.model_dump(exclude_unset=True) == {new: "Hello"}
    both = schema.model_validate({old: "Old one", new: "New one"})
    assert getattr(both, new) == "New one"
    # The error names the field the website sent, so its form can still show it there.
    with pytest.raises(ValidationError) as error:
        schema.model_validate({old: "x" * 1001})
    assert error.value.errors()[0]["loc"] == (old,)
