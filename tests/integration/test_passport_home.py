"""The passport's home page (`GET /me/home`) on a real database.

Rules: app/modules/passport/home.py.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.time import ist_date
from app.modules.leaderboards.service import LeaderboardService
from app.modules.locations.models import Area, City
from app.modules.passport.service import PassportService
from app.modules.scans.models import VisitStatus
from app.modules.users.models import User
from app.modules.venues.models import Venue, VenueStatus
from tests.integration.test_leaderboards import ledger_visit, logged_in
from tests.integration.test_scan_bot import add_customer

pytestmark = pytest.mark.asyncio(loop_scope="session")

# 12:00 on Sunday 15 November 2026 in India.
NOW = datetime(2026, 11, 15, 6, 30, tzinfo=UTC)
HOME_KEYS = {"month", "notchs_this_month", "rank", "next_step", "unnotched"}
# "niche" is the old name of "category".
PLACE_KEYS = {"venue_code", "name", "area", "category", "niche", "colour"}


def on(day: int, month: int = 11) -> datetime:
    """Noon in India on that day of 2026."""
    return datetime(2026, month, day, 6, 30, tzinfo=UTC)


async def add_city(db: AsyncSession) -> City:
    city = City(name="Ahmedabad", slug=f"ahd-{uuid.uuid4().hex[:6]}", state="Gujarat")
    db.add(city)
    await db.flush()
    return city


async def add_place(db: AsyncSession, city: City, name: str = "Kahwa House", **fields) -> Venue:
    """A live place on the map in `city`, a café unless `category` says otherwise."""
    venue = Venue(
        **(
            {
                "city_id": city.id,
                "name": name,
                "slug": f"p-{uuid.uuid4().hex[:10]}",
                "category": "cafe",
                "status": VenueStatus.COUNTER_LIVE,
                "latitude": Decimal("23.03"),
                "longitude": Decimal("72.58"),
            }
            | fields
        )
    )
    db.add(venue)
    await db.commit()
    return venue


async def customer(db: AsyncSession, city: City | None = None) -> User:
    user = await add_customer(db)
    user.city_id = city.id if city else None
    await db.commit()
    return user


async def visits_by_new_customers(db: AsyncSession, venue: Venue, count: int, day: int) -> None:
    for _ in range(count):
        await ledger_visit(db, await customer(db), venue, 12, at=on(day))


async def home(db: AsyncSession, user: User, redis=None, now: datetime = NOW):
    return await PassportService(db, redis=redis).home(user, now)


async def test_home_needs_a_login(api: AsyncClient) -> None:
    api.cookies.clear()
    assert (await api.get("/me/home")).status_code == 401


async def test_a_new_customer_has_an_empty_home(db, redis) -> None:
    page = await home(db, await customer(db), redis)

    assert (page.month, page.notchs_this_month) == ("2026-11", 0)
    assert (page.rank, page.next_step, page.unnotched) == (None, None, None)


async def test_notchs_this_month_are_my_counted_visits_in_india_time(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    places = [await add_place(db, city, f"Place {n}") for n in range(5)]
    await ledger_visit(db, user, places[0], 12, at=on(10))
    # 01:30 on 1 November in India is still 31 October in UTC: it counts for November.
    await ledger_visit(db, user, places[1], 12, at=datetime(2026, 10, 31, 20, 0, tzinfo=UTC))
    # Not this month: 31 October in India.
    await ledger_visit(db, user, places[2], 12, at=on(31, month=10))
    # Removed (revoked) Notchs and other people's Notchs never count.
    revoked = await ledger_visit(db, user, places[3], 12, at=on(12))
    revoked.status, revoked.revoked_reason = VisitStatus.REVOKED, "Fraud (test)"
    await ledger_visit(db, await customer(db, city), places[4], 12, at=on(12))
    await db.commit()

    assert (await home(db, user)).notchs_this_month == 2


async def test_the_month_turns_over_in_india(db) -> None:
    user = await customer(db)
    # 00:30 on 1 December in India is still 30 November in UTC.
    page = await home(db, user, now=datetime(2026, 11, 30, 19, 0, tzinfo=UTC))

    assert (page.month, page.notchs_this_month) == ("2026-12", 0)


async def test_next_step_is_the_place_closest_to_regular(db) -> None:
    city = await add_city(db)
    area = Area(city_id=city.id, name="Navrangpura", slug=f"a-{uuid.uuid4().hex[:8]}")
    db.add(area)
    await db.flush()
    user = await customer(db, city)
    kahwa = await add_place(db, city, "Kahwa House", area_id=area.id)
    once = await add_place(db, city, "Once")
    regular = await add_place(db, city, "Already Regular")
    for day in (1, 2, 3):
        await ledger_visit(db, user, kahwa, 12, at=on(day))
    await ledger_visit(db, user, once, 12, at=on(4))
    # Five visits, ever: already a Regular there, so there is no next step at it.
    for day in (1, 2, 3, 4, 5):
        await ledger_visit(db, user, regular, 12, at=on(day, month=10))

    step = (await home(db, user)).next_step

    assert step is not None
    assert (step.name, step.area) == ("Kahwa House", "Navrangpura")
    assert (step.visits, step.regular_at) == (3, 5)
    assert (step.venue_code, step.category, step.colour) == (kahwa.venue_code, "cafe", "blue")


async def test_next_step_tie_goes_to_the_place_visited_last(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    earlier = await add_place(db, city, "Earlier")
    later = await add_place(db, city, "Later")
    await ledger_visit(db, user, earlier, 12, at=on(1))
    await ledger_visit(db, user, earlier, 12, at=on(3))
    await ledger_visit(db, user, later, 12, at=on(2))
    await ledger_visit(db, user, later, 12, at=on(8))

    assert (await home(db, user)).next_step.name == "Later"


async def test_next_step_skips_removed_visits_and_closed_places(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    paused = await add_place(db, city, "Paused", status=VenueStatus.PAUSED)
    for day in (1, 2, 3):
        await ledger_visit(db, user, paused, 12, at=on(day))
    kahwa = await add_place(db, city, "Kahwa House")
    await ledger_visit(db, user, kahwa, 12, at=on(4))
    await ledger_visit(db, user, kahwa, 12, at=on(5))
    revoked = await ledger_visit(db, user, kahwa, 12, at=on(6))
    revoked.status, revoked.revoked_reason = VisitStatus.REVOKED, "Fraud (test)"
    await db.commit()

    step = (await home(db, user)).next_step

    assert (step.name, step.visits) == ("Kahwa House", 2)


async def test_no_next_step_when_already_regular_everywhere(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    regular = await add_place(db, city)
    for day in range(1, 7):
        await ledger_visit(db, user, regular, 12, at=on(day))

    assert (await home(db, user)).next_step is None


async def test_unnotched_is_the_busiest_place_this_week_i_have_not_been_to(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    busiest = await add_place(db, city, "Sabar Turf", category="turf_gym")
    await visits_by_new_customers(db, busiest, 3, day=15)
    # Fewer customers, on the window's first day (six days ago).
    quieter = await add_place(db, city, "Quieter")
    await visits_by_new_customers(db, quieter, 2, day=9)
    # Never suggested: a place I have a Notch at, one hidden from Discover, one without a
    # location, one whose visits are a week old, and one in another city.
    mine = await add_place(db, city, "Mine")
    await ledger_visit(db, user, mine, 12, at=on(1))
    await visits_by_new_customers(db, mine, 5, day=14)
    hidden = await add_place(db, city, "Hidden", visible_on_discover=False)
    await visits_by_new_customers(db, hidden, 5, day=14)
    unlocated = await add_place(db, city, "Unlocated", latitude=None, longitude=None)
    await visits_by_new_customers(db, unlocated, 5, day=14)
    last_week = await add_place(db, city, "Last week")
    await visits_by_new_customers(db, last_week, 5, day=8)
    elsewhere = await add_place(db, await add_city(db), "Elsewhere")
    await visits_by_new_customers(db, elsewhere, 5, day=14)

    unnotched = (await home(db, user)).unnotched

    assert unnotched is not None
    assert unnotched.name == "Sabar Turf"
    assert (unnotched.category, unnotched.colour) == ("turf_gym", "green")
    # Which place, never how many people went there.
    assert set(unnotched.model_dump()) == PLACE_KEYS


async def test_one_person_cannot_make_a_place_trending(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    place = await add_place(db, city)
    regular = await customer(db)
    for day in range(9, 16):
        await ledger_visit(db, regular, place, 12, at=on(day))

    assert (await home(db, user)).unnotched is None


async def test_a_trending_tie_goes_to_the_place_higher_on_the_map(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    aroma = await add_place(db, city, "Aroma")
    zest = await add_place(db, city, "Zest")
    # Two customers at each this week; one of Zest's also came on the 1st: a higher map score.
    await visits_by_new_customers(db, aroma, 2, day=14)
    await visits_by_new_customers(db, zest, 1, day=14)
    fan = await customer(db)
    await ledger_visit(db, fan, zest, 12, at=on(14))
    await ledger_visit(db, fan, zest, 12, at=on(1))

    assert (await home(db, user)).unnotched.name == "Zest"


async def test_no_home_city_means_no_rank_and_no_suggestion(db, redis) -> None:
    city = await add_city(db)
    place = await add_place(db, city)
    await visits_by_new_customers(db, place, 3, day=14)
    user = await customer(db)

    page = await home(db, user, redis)

    assert (page.rank, page.unnotched) == (None, None)


async def test_rank_this_month_in_my_home_city(db, redis) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    ahead = await customer(db, city)
    board = LeaderboardService(redis)
    await board.add_points(city.id, ahead.id, 30, date(2026, 11, 3))
    await board.add_points(city.id, user.id, 12, date(2026, 11, 10))
    # Last month's points are on another board.
    await board.add_points(city.id, user.id, 99, date(2026, 10, 10))

    rank = (await home(db, user, redis)).rank

    assert rank is not None
    assert (rank.rank, rank.city.id, rank.city.name) == (2, city.id, "Ahmedabad")


async def test_no_notch_this_month_means_no_rank(db, redis) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    await LeaderboardService(redis).add_points(city.id, user.id, 12, date(2026, 10, 10))

    assert (await home(db, user, redis)).rank is None


class DownRedis:
    async def zscore(self, *_args, **_kwargs):
        raise RedisConnectionError("down")


async def test_redis_down_only_hides_the_rank(db) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    place = await add_place(db, city)
    await ledger_visit(db, user, place, 12, at=on(10))

    page = await home(db, user, DownRedis())

    assert (page.notchs_this_month, page.rank) == (1, None)
    assert page.next_step is not None


async def test_home_endpoint(api: AsyncClient, db, redis) -> None:
    city = await add_city(db)
    user = await customer(db, city)
    now = datetime.now(UTC)
    mine = await add_place(db, city, "Kahwa House")
    visit = await ledger_visit(db, user, mine, 12, at=now)
    await LeaderboardService(redis).add_points(city.id, user.id, 12, visit.visit_date)
    trending = await add_place(db, city, "Sabar Turf", category="turf_gym")
    others = [await customer(db) for _ in range(2)]
    for other in others:
        await ledger_visit(db, other, trending, 12, at=now - timedelta(days=1))
    cookies = await logged_in(api, db, redis, user)

    response = await api.get("/me/home", cookies=cookies)

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert set(data) == HOME_KEYS
    assert data["month"] == ist_date(now).strftime("%Y-%m")
    assert data["notchs_this_month"] == 1
    assert data["rank"] == {"rank": 1, "city": {"id": str(city.id), "name": "Ahmedabad"}}
    assert data["next_step"]["name"] == "Kahwa House"
    assert (data["next_step"]["visits"], data["next_step"]["regular_at"]) == (1, 5)
    assert data["unnotched"]["name"] == "Sabar Turf"
    assert set(data["unnotched"]) == PLACE_KEYS
    # Nothing about the other customers: no phone numbers, no ids.
    text = response.text
    for other in others:
        assert other.phone_e164 not in text and str(other.id) not in text
