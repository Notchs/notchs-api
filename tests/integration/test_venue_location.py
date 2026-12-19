"""A venue's place on the map, from its Google Maps link: the form, approval and the admin's fix."""

import uuid
from decimal import Decimal

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.google_maps import Pin
from app.modules.admin_users.models import AdminRole
from app.modules.locations.models import Area, City
from app.modules.venue_applications.models import VenueApplication
from app.modules.venues.models import Venue, VenueStatus
from tests.integration.test_admin import admin_cookies, approve, make_admin  # noqa: F401  (fixture)
from tests.integration.test_venue_applications import (  # noqa: F401  (fixtures)
    city,
    email,
    form,
    submit,
    verified_token,
)
from tests.integration.test_venue_map import add_place

pytestmark = pytest.mark.asyncio(loop_scope="session")

LINK = "https://maps.app.goo.gl/AbCdEf123"
PIN = Pin(Decimal("23.019468"), Decimal("72.528920"))


async def located(api: AsyncClient, venue: Venue, cookies, **body: object) -> Response:
    return await api.patch(f"/admin/venues/{venue.venue_code}/location", json=body, cookies=cookies)


async def on_map(api: AsyncClient, redis, city: City) -> list[dict]:  # noqa: F811
    await redis.flushall()  # the map is cached for a minute
    body = (await api.get("/venues/map", params={"city": city.slug})).json()
    return body["data"]["venues"]["features"]


async def application(db: AsyncSession, response: Response) -> VenueApplication:
    assert response.status_code == 201, response.text
    code = response.json()["data"]["application_code"]
    return await db.scalar(
        select(VenueApplication).where(VenueApplication.application_code == code)
    )


# --- the form -------------------------------------------------------------------------------------


async def test_the_link_alone_puts_a_venue_on_the_map(
    api: AsyncClient,
    db: AsyncSession,
    redis,
    outbox,
    maps,
    admin_cookies,  # noqa: F811
    city: City,  # noqa: F811
    email: str,  # noqa: F811
) -> None:
    maps.pin = PIN
    token = await verified_token(api, outbox, email)

    row = await application(db, await submit(api, form(token, city, google_maps_url=LINK)))
    assert (row.latitude, row.longitude) == PIN
    assert maps.asked == [LINK]

    approved = await approve(api, admin_cookies, row.application_code)
    assert approved.status_code == 200, approved.text
    venue = await db.get(Venue, uuid.UUID(approved.json()["data"]["venue_id"]))
    assert (venue.latitude, venue.longitude) == PIN
    assert await on_map(api, redis, city) == []  # signed, not live yet

    venue.status = VenueStatus.COUNTER_LIVE
    await db.commit()
    (feature,) = await on_map(api, redis, city)
    assert feature["geometry"]["coordinates"] == [72.52892, 23.019468]


async def test_a_link_without_a_pin_does_not_stop_the_application(
    api: AsyncClient,
    db: AsyncSession,
    outbox,
    city: City,  # noqa: F811
    email: str,  # noqa: F811
) -> None:
    token = await verified_token(api, outbox, email)

    row = await application(db, await submit(api, form(token, city)))

    assert (row.latitude, row.longitude) == (None, None)


async def test_coordinates_sent_with_the_form_win(
    api: AsyncClient,
    db: AsyncSession,
    outbox,
    maps,
    city: City,  # noqa: F811
    email: str,  # noqa: F811
) -> None:
    maps.pin = PIN
    token = await verified_token(api, outbox, email)

    body = form(token, city, latitude="23.022505", longitude="72.571362")
    row = await application(db, await submit(api, body))

    assert (row.latitude, row.longitude) == (Decimal("23.022505"), Decimal("72.571362"))
    assert maps.asked == []


async def test_an_unverified_form_never_makes_us_open_a_link(
    api: AsyncClient,
    maps,
    city: City,  # noqa: F811
) -> None:
    assert (await submit(api, form("x" * 43, city))).status_code == 400
    assert maps.asked == []


# --- the admin ------------------------------------------------------------------------------------


async def test_admin_locates_a_venue_from_its_link(
    api: AsyncClient,
    db: AsyncSession,
    redis,
    maps,
    admin_cookies,  # noqa: F811
    city: City,  # noqa: F811
) -> None:
    maps.pin = PIN
    area = Area(city_id=city.id, name="Vastrapur", slug="vastrapur")
    db.add(area)
    venue = await add_place(db, city, "Test Cafe", latitude=None, longitude=None)
    await db.commit()
    assert await on_map(api, redis, city) == []

    response = await located(api, venue, admin_cookies, google_maps_url=LINK, area_id=str(area.id))

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "venue_code": venue.venue_code,
        "latitude": "23.019468",
        "longitude": "72.528920",
        "area": "Vastrapur",
    }
    (feature,) = await on_map(api, redis, city)
    assert feature["geometry"]["coordinates"] == [72.52892, 23.019468]
    assert feature["properties"]["area"] == "Vastrapur"
    listed = await api.get("/admin/venues", params={"q": venue.venue_code}, cookies=admin_cookies)
    (row,) = listed.json()["data"]["items"]
    assert (row["latitude"], row["longitude"]) == ("23.019468", "72.528920")


async def test_admin_types_coordinates_and_the_area_stays(
    api: AsyncClient,
    db: AsyncSession,
    maps,
    admin_cookies,  # noqa: F811
    city: City,  # noqa: F811
) -> None:
    area = Area(city_id=city.id, name="Vastrapur", slug="vastrapur")
    db.add(area)
    await db.flush()
    venue = await add_place(db, city, "Test Cafe", area_id=area.id)
    await db.commit()

    response = await located(api, venue, admin_cookies, latitude="23.5", longitude="72.5")

    assert response.status_code == 200, response.text
    await db.refresh(venue)
    assert (venue.latitude, venue.longitude) == (Decimal("23.5"), Decimal("72.5"))
    assert venue.area_id == area.id
    assert maps.asked == []


async def test_the_area_alone_keeps_the_pin(
    api: AsyncClient,
    db: AsyncSession,
    admin_cookies,  # noqa: F811
    city: City,  # noqa: F811
) -> None:
    area = Area(city_id=city.id, name="Vastrapur", slug="vastrapur")
    db.add(area)
    venue = await add_place(db, city, "Test Cafe", latitude=PIN.latitude, longitude=PIN.longitude)
    await db.commit()

    assert (await located(api, venue, admin_cookies, area_id=str(area.id))).status_code == 200

    await db.refresh(venue)
    assert (venue.latitude, venue.longitude, venue.area_id) == (*PIN, area.id)


async def test_a_link_without_a_pin_changes_nothing(
    api: AsyncClient,
    db: AsyncSession,
    admin_cookies,  # noqa: F811
    city: City,  # noqa: F811
) -> None:
    venue = await add_place(db, city, "Test Cafe", latitude=PIN.latitude, longitude=PIN.longitude)
    await db.commit()

    response = await located(api, venue, admin_cookies, google_maps_url=LINK)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "admin.maps_link_unreadable"
    await db.refresh(venue)
    assert (venue.latitude, venue.longitude) == PIN


async def test_an_area_of_another_city_is_refused(
    api: AsyncClient,
    db: AsyncSession,
    admin_cookies,  # noqa: F811
    city: City,  # noqa: F811
) -> None:
    other = City(name="Rajkot", slug=f"raj-{uuid.uuid4().hex[:6]}", state="Gujarat")
    db.add(other)
    await db.flush()
    far = Area(city_id=other.id, name="Mavdi", slug="mavdi")
    db.add(far)
    venue = await add_place(db, city, "Test Cafe")
    await db.commit()

    # Read now: a refused request rolls back, which would expire the rows.
    url, area_ids = f"/admin/venues/{venue.venue_code}/location", [str(far.id), str(uuid.uuid4())]

    for area_id in area_ids:
        response = await api.patch(url, json={"area_id": area_id}, cookies=admin_cookies)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "admin.venue_area_invalid"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"latitude": "23.5"},
        {"google_maps_url": LINK, "latitude": "23.5", "longitude": "72.5"},
        {"google_maps_url": "https://evil.example/maps"},
        {"latitude": "95", "longitude": "72.5"},
    ],
)
async def test_bad_bodies_are_refused(
    api: AsyncClient,
    db: AsyncSession,
    admin_cookies,  # noqa: F811
    city: City,  # noqa: F811
    body: dict[str, str],
) -> None:
    venue = await add_place(db, city, "Test Cafe")
    await db.commit()
    assert (await located(api, venue, admin_cookies, **body)).status_code == 422


async def test_only_a_full_admin_may_move_a_venue(
    api: AsyncClient,
    db: AsyncSession,
    redis,
    city: City,  # noqa: F811
) -> None:
    venue = await add_place(db, city, "Test Cafe")
    await db.commit()
    api.cookies.clear()
    coordinates = {"latitude": "23.5", "longitude": "72.5"}

    assert (await located(api, venue, {}, **coordinates)).status_code == 401
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    assert (await located(api, venue, reviewer, **coordinates)).status_code == 403


async def test_an_unknown_venue(api: AsyncClient, admin_cookies) -> None:  # noqa: F811
    response = await api.patch(
        "/admin/venues/VEN-00000000/location",
        json={"latitude": "23.5", "longitude": "72.5"},
        cookies=admin_cookies,
    )
    assert response.status_code == 404
