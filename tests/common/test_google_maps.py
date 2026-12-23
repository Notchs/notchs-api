"""The pin inside a full Google Maps link, no network (short links: tests/clients)."""

from decimal import Decimal

import pytest

from app.common.google_maps import pin_in_url

PIN = (Decimal("23.019468"), Decimal("72.528920"))
PLACE = "https://www.google.com/maps/place/Kahwa+House"


@pytest.mark.parametrize(
    "url",
    [
        f"{PLACE}/@23.0257306,72.5282796,17z/data=!4m6!3m5!1s0x0:0x1!8m2!3d23.019468!4d72.52892",
        f"{PLACE}/data=%213d23.019468%214d72.52892",
        # The same place twice is still one place.
        f"{PLACE}/data=!3d23.019468!4d72.52892!8m2!3d23.019468!4d72.52892",
        "https://www.google.com/maps/search/23.019468,+72.52892?entry=tts",
        "https://www.google.com/maps/search/23.019468,%2072.52892",
        "https://www.google.com/maps/place/23.019468,72.52892/@23.1,72.6,17z",
        "https://maps.google.com/?q=23.019468,72.52892",
        "https://maps.google.com/maps?q=loc:23.019468,72.52892",
        "https://www.google.com/maps/search/?api=1&query=23.019468%2C72.52892",
    ],
)
def test_reads_the_exact_pin(url: str) -> None:
    assert pin_in_url(url) == PIN


def test_rounds_to_what_the_database_keeps() -> None:
    assert pin_in_url(f"{PLACE}/data=!3d23.01946849!4d72.52892039") == PIN


def test_reads_places_south_and_west() -> None:
    pin = pin_in_url("https://maps.google.com/?q=-33.8568,-70.6483")
    assert pin == (Decimal("-33.8568"), Decimal("-70.6483"))


@pytest.mark.parametrize(
    "url",
    [
        # Only where the map was scrolled to, not the place.
        f"{PLACE}/@23.0257306,72.5282796,17z",
        "https://maps.google.com/?q=Kahwa+House,+Ahmedabad",
        "https://maps.google.com/?ll=23.0257306,72.5282796",
        # Two different places: which one is it?
        "https://www.google.com/maps/dir/A/B/data=!3d23.01!4d72.52!3d23.09!4d72.59",
        "https://maps.google.com/?q=95.5,72.5",
        "https://maps.google.com/?q=23.5,190.5",
        PLACE,
    ],
)
def test_never_guesses(url: str) -> None:
    assert pin_in_url(url) is None
