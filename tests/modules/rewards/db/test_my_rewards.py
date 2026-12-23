"""GET /me/rewards: the rewards a customer can see at each place, with their points there."""

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.modules.rewards.models import Reward, RewardStatus
from tests.integration.test_leaderboards import logged_in
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.rewards.db.helpers import add_reward, live_place, regular, switch_on

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
async def place(api: AsyncClient, db, redis, owner):
    """A live place with rewards on, a 50-point reward switched on, and a customer with 5
    Notchs there (50 points), the last one today."""
    venue = await live_place(db, owner["venue_id"])
    reward = await add_reward(db, venue.id, points=50, is_on=True)
    customer = await regular(db, venue, 5)
    return {
        "venue": venue,
        "reward": reward,
        "me": await logged_in(api, db, redis, customer),
    }


async def my_rewards(api: AsyncClient, cookies) -> dict:
    response = await api.get("/me/rewards", cookies=cookies)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_lists_the_place_its_rewards_and_my_points(api: AsyncClient, place) -> None:
    data = await my_rewards(api, place["me"])

    assert data["points_per_visit"] == 10
    (here,) = data["places"]
    assert (here["venue_code"], here["venue_name"]) == (
        place["venue"].venue_code,
        place["venue"].name,
    )
    assert (here["points"], here["counted_visits"], here["notched_today"]) == (50, 5, True)
    assert here["waiting"] is None
    (reward,) = here["rewards"]
    assert reward == {
        "reward_code": place["reward"].reward_code,
        "name": "Free Cold Coffee",
        "points_needed": 50,
        "visits_needed": 5,
        "points_to_go": 0,
        "sold_out_today": False,
        "can_claim": True,
    }


async def test_points_to_go_and_no_claim_without_a_notch_today(
    api: AsyncClient, db, redis, place
) -> None:
    yesterday_only = await regular(db, place["venue"], 3, today=False)

    (here,) = (await my_rewards(api, await logged_in(api, db, redis, yesterday_only)))["places"]

    assert (here["points"], here["notched_today"]) == (30, False)
    (reward,) = here["rewards"]
    assert (reward["points_to_go"], reward["can_claim"]) == (20, False)


async def test_enough_points_but_no_notch_today_cannot_claim(
    api: AsyncClient, db, redis, place
) -> None:
    from_home = await regular(db, place["venue"], 5, today=False)

    (here,) = (await my_rewards(api, await logged_in(api, db, redis, from_home)))["places"]

    (reward,) = here["rewards"]
    assert (reward["points_to_go"], reward["can_claim"]) == (0, False)


async def test_only_rewards_customers_may_see(api: AsyncClient, db, place) -> None:
    venue_id = place["venue"].id
    await add_reward(db, venue_id, RewardStatus.PENDING, points=30, name="Free Chai")
    await add_reward(db, venue_id, RewardStatus.REJECTED, points=30, name="Free Water")
    await add_reward(db, venue_id, points=30, is_on=False, name="Free Bun Maska")
    cheap = await add_reward(db, venue_id, points=30, is_on=True, name="Free Cutting Chai")

    (here,) = (await my_rewards(api, place["me"]))["places"]

    # Cheapest first; pending, turned-down and switched-off rewards never show.
    assert [r["reward_code"] for r in here["rewards"]] == [
        cheap.reward_code,
        place["reward"].reward_code,
    ]


async def test_nothing_while_rewards_are_off_at_the_place(api: AsyncClient, db, place) -> None:
    await switch_on(db, place["venue"].id, on=False)

    assert (await my_rewards(api, place["me"]))["places"] == []


async def test_a_waiting_code_shows_locks_the_points_and_survives_a_pause(
    api: AsyncClient, db, place
) -> None:
    claimed = await api.post(
        f"/me/rewards/{place['reward'].reward_code}/claim", cookies=place["me"]
    )
    assert claimed.status_code == 201, claimed.text

    (here,) = (await my_rewards(api, place["me"]))["places"]
    assert here["points"] == 0  # 50 locked by the code
    assert here["waiting"]["code"] == claimed.json()["data"]["code"]
    assert here["waiting"]["status"] == "waiting"
    assert here["rewards"][0]["can_claim"] is False

    await db.execute(update(Reward).where(Reward.id == place["reward"].id).values(is_on=False))
    await db.commit()

    (here,) = (await my_rewards(api, place["me"]))["places"]
    assert here["rewards"] == []
    assert here["waiting"]["code"] == claimed.json()["data"]["code"]


async def test_sold_out_for_today(api: AsyncClient, db, redis, place) -> None:
    await db.execute(update(Reward).where(Reward.id == place["reward"].id).values(daily_limit=1))
    await db.commit()
    first = await regular(db, place["venue"], 5)
    claimed = await api.post(
        f"/me/rewards/{place['reward'].reward_code}/claim",
        cookies=await logged_in(api, db, redis, first),
    )
    assert claimed.status_code == 201, claimed.text

    (here,) = (await my_rewards(api, place["me"]))["places"]

    (reward,) = here["rewards"]
    assert (reward["sold_out_today"], reward["can_claim"]) == (True, False)


async def test_only_places_with_my_notchs(api: AsyncClient, db, redis, place) -> None:
    # Another place with a reward on, where this customer has never been.
    other, _ = await add_venue(db)
    await live_place(db, other.id)
    await add_reward(db, other.id, points=30, is_on=True)
    newcomer = await regular(db, other, 1)

    mine = (await my_rewards(api, place["me"]))["places"]
    theirs = (await my_rewards(api, await logged_in(api, db, redis, newcomer)))["places"]

    assert [p["venue_code"] for p in mine] == [place["venue"].venue_code]
    assert [p["venue_code"] for p in theirs] == [other.venue_code]


async def test_needs_a_customer_login(api: AsyncClient) -> None:
    response = await api.get("/me/rewards")

    assert response.status_code == 401
