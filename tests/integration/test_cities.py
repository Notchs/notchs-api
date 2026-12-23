"""`GET /cities` on a real database: which cities it lists, in what order, and its limit."""

import uuid
from decimal import Decimal

import pytest
from fakeredis import FakeAsyncRedis, FakeServer
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import get_redis
from app.main import app
from app.modules.locations.models import City, CityStatus
from app.modules.locations.router import MAX_REQUESTS_PER_MINUTE

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def add_city(db: AsyncSession, name: str, **fields) -> City:
    data = {"status": CityStatus.LIVE, "state": "Gujarat"} | fields
    city = City(name=name, slug=f"{name.lower()}-{uuid.uuid4().hex[:6]}", **data)
    db.add(city)
    await db.flush()
    return city


async def test_lists_live_cities_with_their_centre(api: AsyncClient, db: AsyncSession) -> None:
    city = await add_city(
        db, "Ahmedabad", latitude=Decimal("23.022505"), longitude=Decimal("72.571365")
    )
    await add_city(db, "Surat", status=CityStatus.COMING_SOON)
    await add_city(db, "Vadodara", status=CityStatus.HIDDEN)
    await db.commit()

    # No login: the list is public.
    response = await api.get("/cities")

    assert response.status_code == 200
    assert response.json()["data"] == [
        {
            "id": str(city.id),
            "slug": city.slug,
            "name": "Ahmedabad",
            "center": [72.571365, 23.022505],
        }
    ]
    assert response.headers["cache-control"] == "public, max-age=300"


async def test_a_city_without_coordinates_can_still_be_picked(
    api: AsyncClient, db: AsyncSession
) -> None:
    await add_city(db, "Rajkot")
    await db.commit()

    (city,) = (await api.get("/cities")).json()["data"]

    assert (city["name"], city["center"]) == ("Rajkot", None)


async def test_sort_order_comes_first_then_a_to_z(api: AsyncClient, db: AsyncSession) -> None:
    await add_city(db, "Rajkot", sort_order=1)
    await add_city(db, "Ahmedabad", sort_order=1)
    await add_city(db, "Surat", sort_order=0)
    await db.commit()

    body = (await api.get("/cities")).json()

    assert [c["name"] for c in body["data"]] == ["Surat", "Ahmedabad", "Rajkot"]


async def test_no_live_city_is_an_empty_list(api: AsyncClient) -> None:
    response = await api.get("/cities")
    assert response.status_code == 200
    assert response.json()["data"] == []


async def test_too_many_calls_from_one_address_are_refused(api: AsyncClient, redis) -> None:
    # The test client always comes from 203.0.113.7 (tests/integration/conftest.py).
    await redis.set("rl:cities:203.0.113.7", MAX_REQUESTS_PER_MINUTE, ex=60)

    response = await api.get("/cities")

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "cities.rate_limited"


async def test_the_list_still_works_when_redis_is_down(api: AsyncClient, db: AsyncSession) -> None:
    await add_city(db, "Rajkot")
    await db.commit()
    server = FakeServer()
    server.connected = False
    # The api fixture removes its overrides, this one included, when the test ends.
    app.dependency_overrides[get_redis] = lambda: FakeAsyncRedis(
        server=server, decode_responses=True
    )

    response = await api.get("/cities")

    assert response.status_code == 200
    assert [c["name"] for c in response.json()["data"]] == ["Rajkot"]
