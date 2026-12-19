"""What `GET /cities` sends, no database (endpoint: tests/integration/test_cities.py)."""

from decimal import Decimal

from app.common.ids import new_uuid
from app.modules.locations.models import City
from app.modules.locations.service import CityService


class FakeCities:
    def __init__(self, *cities: City) -> None:
        self.cities = cities

    async def list_live(self) -> tuple[City, ...]:
        return self.cities


async def test_a_city_without_coordinates_is_still_listed() -> None:
    located = City(
        id=new_uuid(),
        name="Ahmedabad",
        slug="ahmedabad",
        latitude=Decimal("23.022505"),
        longitude=Decimal("72.571365"),
    )
    unlocated = City(id=new_uuid(), name="Rajkot", slug="rajkot")

    cities = await CityService(FakeCities(located, unlocated)).live_cities()

    assert [(c.slug, c.center) for c in cities] == [
        ("ahmedabad", (72.571365, 23.022505)),
        ("rajkot", None),
    ]
