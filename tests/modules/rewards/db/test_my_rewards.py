"""A customer's rewards page (`/me/rewards`, `/me/rewards/history`), the counter's "codes
waiting" badge (`/venue/me`) and the "reward ready" line in the scan reply, on a real database."""

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.modules.rewards.models import Redemption
from app.modules.scans import replies
from app.modules.venues.models import Venue, VenueStatus
from tests.integration.test_leaderboards import logged_in
from tests.integration.test_scan_bot import add_customer, code_now, receive, scan_text
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.rewards.db.helpers import (
    add_reward,
    ago,
    live_place,
    regular,
    switch_on,
    visits,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
async def place(api: AsyncClient, db, redis, owner):
    """A live place with rewards on: a paused 30-point reward, a 50 and a 100 switched on, and a
    customer with 5 Notchs there (50 points), the last one today."""
    venue = await live_place(db, owner["venue_id"])
    await add_reward(db, venue.id, points=30, name="Free Cookie")
    reward = await add_reward(db, venue.id, points=50, is_on=True)
    await add_reward(db, venue.id, points=100, is_on=True, name="Free Lunch")
    customer = await regular(db, venue, 5)
    return {
        "venue": venue,
        "venue_code": venue.venue_code,
        "staff": owner["cookies"],
        "reward": reward.reward_code,
        "me": await logged_in(api, db, redis, customer),
    }


async def my_rewards(api: AsyncClient, cookies) -> dict:
    response = await api.get("/me/rewards", cookies=cookies)
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def claim(api: AsyncClient, place) -> dict:
    response = await api.post(f"/me/rewards/{place['reward']}/claim", cookies=place["me"])
    assert response.status_code == 201, response.text
    return response.json()["data"]


async def decide(api: AsyncClient, place, claimed: dict, reason: str | None = None) -> None:
    url = f"/venue/redemptions/{claimed['redemption_code']}"
    if reason is None:
        response = await api.post(f"{url}/give", cookies=place["staff"])
    else:
        response = await api.post(f"{url}/reject", json={"reason": reason}, cookies=place["staff"])
    assert response.status_code == 200, response.text


async def set_status(db, venue_code: str, **values) -> None:
    await db.execute(update(Venue).where(Venue.venue_code == venue_code).values(**values))
    await db.commit()


# --- /me/rewards ------------------------------------------------------------------------------


async def test_my_rewards_show_points_and_what_is_ready(api: AsyncClient, place) -> None:
    data = await my_rewards(api, place["me"])

    assert (data["points_per_visit"], data["ready_count"]) == (10, 1)
    (here,) = data["places"]
    assert here["venue_code"] == place["venue_code"]
    assert (here["venue_name"], here["category"]) == ("Kahwa House", "cafe")
    assert (here["visits"], here["points"]) == (5, 50)
    assert (here["on_notchs"], here["rewards_enabled"], here["notched_today"]) == (True,) * 3
    cookie, coffee, lunch = here["rewards"]
    assert (cookie["name"], cookie["is_paused"], cookie["is_ready"]) == ("Free Cookie", True, False)
    assert cookie["can_claim"] is False
    assert coffee == {
        "reward_code": place["reward"],
        "name": "Free Cold Coffee",
        "points_needed": 50,
        "is_paused": False,
        "is_ready": True,
        "visits_to_go": 0,
        "can_claim": True,
    }
    assert (lunch["is_ready"], lunch["visits_to_go"], lunch["can_claim"]) == (False, 5, False)
    assert here["ready_reward"] == coffee
    assert here["next_reward"] == lunch
    assert here["waiting"] is None


async def test_ready_but_not_claimable_without_a_notch_today(
    api: AsyncClient, db, redis, place
) -> None:
    customer = await regular(db, place["venue"], 5, today=False)

    (here,) = (await my_rewards(api, await logged_in(api, db, redis, customer)))["places"]

    assert here["notched_today"] is False
    assert here["ready_reward"]["is_ready"] is True
    assert here["ready_reward"]["can_claim"] is False


async def test_a_claimed_code_shows_as_waiting_and_locks_the_points(
    api: AsyncClient, place
) -> None:
    claimed = await claim(api, place)

    data = await my_rewards(api, place["me"])

    (here,) = data["places"]
    assert data["ready_count"] == 0
    assert here["points"] == 0
    assert here["ready_reward"] is None
    assert here["waiting"]["code"] == claimed["code"]
    assert here["waiting"]["status"] == "waiting"
    assert here["waiting"]["reward_name"] == "Free Cold Coffee"


async def test_given_points_are_spent_and_returned_points_come_back(
    api: AsyncClient, place
) -> None:
    await decide(api, place, await claim(api, place), "stock")
    back = (await my_rewards(api, place["me"]))["places"][0]
    await decide(api, place, await claim(api, place))
    spent = (await my_rewards(api, place["me"]))["places"][0]

    assert (back["points"], back["waiting"]) == (50, None)
    assert (spent["points"], spent["waiting"], spent["ready_reward"]) == (0, None, None)
    assert spent["next_reward"]["name"] == "Free Cold Coffee"
    assert spent["next_reward"]["visits_to_go"] == 5


@pytest.mark.parametrize("status", [VenueStatus.PAUSED, VenueStatus.CLOSED])
async def test_a_place_off_notchs_keeps_the_points_but_nothing_is_claimable(
    api: AsyncClient, db, place, status
) -> None:
    await set_status(db, place["venue_code"], status=status)

    data = await my_rewards(api, place["me"])

    (here,) = data["places"]
    assert data["ready_count"] == 0
    assert (here["on_notchs"], here["points"]) == (False, 50)
    assert here["ready_reward"] is None
    assert not any(reward["can_claim"] for reward in here["rewards"])


async def test_rewards_switched_off_at_a_place_are_not_shown(api: AsyncClient, db, place) -> None:
    await switch_on(db, place["venue"].id, on=False)

    data = await my_rewards(api, place["me"])

    (here,) = data["places"]
    assert (data["ready_count"], here["rewards_enabled"], here["points"]) == (0, False, 50)
    assert (here["rewards"], here["ready_reward"], here["next_reward"]) == ([], None, None)


async def test_ready_places_come_first_then_most_points(api: AsyncClient, db, redis, place) -> None:
    customer = await regular(db, place["venue"], 5)
    elsewhere, _ = await add_venue(db, name="Chai Point")
    await visits(db, customer, elsewhere, 8)

    data = await my_rewards(api, await logged_in(api, db, redis, customer))

    assert [p["venue_name"] for p in data["places"]] == ["Kahwa House", "Chai Point"]
    chai = data["places"][1]
    assert (chai["points"], chai["rewards_enabled"], chai["rewards"]) == (80, False, [])


async def test_only_my_own_places_and_claims(api: AsyncClient, db, redis, place) -> None:
    await claim(api, place)
    newcomer = await add_customer(db)
    other = await regular(db, place["venue"], 2)

    empty = await my_rewards(api, await logged_in(api, db, redis, newcomer))
    theirs = await my_rewards(api, await logged_in(api, db, redis, other))
    anonymous = await api.get("/me/rewards")

    assert empty == {"points_per_visit": 10, "ready_count": 0, "places": []}
    (here,) = theirs["places"]
    assert (here["visits"], here["points"], here["waiting"]) == (2, 20, None)
    assert anonymous.status_code == 401


# --- /me/rewards/history ----------------------------------------------------------------------


async def test_history_lists_finished_claims_newest_first(api: AsyncClient, place) -> None:
    rejected = await claim(api, place)
    await decide(api, place, rejected, "stock")
    given = await claim(api, place)
    await decide(api, place, given)

    response = await api.get("/me/rewards/history", cookies=place["me"])

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["total"] == 2
    newest, oldest = data["items"]
    assert (newest["redemption_code"], newest["status"], newest["result"]) == (
        given["redemption_code"],
        "given",
        "given",
    )
    assert (oldest["redemption_code"], oldest["result"], oldest["reject_reason"]) == (
        rejected["redemption_code"],
        "returned",
        "stock",
    )
    assert newest["venue_code"] == place["venue_code"]
    assert newest["closed_at"] is not None


async def test_history_pages(api: AsyncClient, place) -> None:
    for reason in ("stock", "other"):
        await decide(api, place, await claim(api, place), reason)

    first = await api.get("/me/rewards/history?page=1&size=1", cookies=place["me"])
    second = await api.get("/me/rewards/history?page=2&size=1", cookies=place["me"])

    assert first.json()["data"]["total"] == 2
    assert first.json()["data"]["items"][0]["reject_reason"] == "other"
    assert second.json()["data"]["items"][0]["reject_reason"] == "stock"


async def test_a_waiting_code_is_not_history_until_it_expires(api: AsyncClient, db, place) -> None:
    claimed = await claim(api, place)
    waiting = (await api.get("/me/rewards/history", cookies=place["me"])).json()["data"]
    await db.execute(
        update(Redemption)
        .where(Redemption.redemption_code == claimed["redemption_code"])
        .values(expires_at=ago(minutes=1))
    )
    await db.commit()
    expired = (await api.get("/me/rewards/history", cookies=place["me"])).json()["data"]

    assert (waiting["total"], waiting["items"]) == (0, [])
    (item,) = expired["items"]
    assert (item["status"], item["result"]) == ("expired", "returned")
    assert item["closed_at"] == item["expires_at"]  # it ended when its time ran out


async def test_history_never_shows_another_customers_claims(
    api: AsyncClient, db, redis, place
) -> None:
    await decide(api, place, await claim(api, place))
    other = await regular(db, place["venue"], 5)

    response = await api.get("/me/rewards/history", cookies=await logged_in(api, db, redis, other))
    anonymous = await api.get("/me/rewards/history")

    assert (response.json()["data"]["total"], response.json()["data"]["items"]) == (0, [])
    assert anonymous.status_code == 401


# --- /venue/me: codes waiting -----------------------------------------------------------------


async def test_the_venue_session_counts_codes_waiting(api: AsyncClient, db, place) -> None:
    async def waiting_codes() -> int:
        response = await api.get("/venue/me", cookies=place["staff"])
        assert response.status_code == 200, response.text
        return response.json()["data"]["waiting_codes"]

    before = await waiting_codes()
    claimed = await claim(api, place)
    during = await waiting_codes()
    await decide(api, place, claimed)
    after = await waiting_codes()
    refused = await api.post(f"/me/rewards/{place['reward']}/claim", cookies=place["me"])

    assert refused.status_code >= 400  # 0 points left: nothing waits
    assert (before, during, after, await waiting_codes()) == (0, 1, 0, 0)


async def test_an_expired_code_is_not_counted_as_waiting(api: AsyncClient, db, place) -> None:
    claimed = await claim(api, place)
    await db.execute(
        update(Redemption)
        .where(Redemption.redemption_code == claimed["redemption_code"])
        .values(expires_at=ago(minutes=1))
    )
    await db.commit()

    response = await api.get("/venue/me", cookies=place["staff"])

    assert response.json()["data"]["waiting_codes"] == 0


# --- the scan reply ---------------------------------------------------------------------------


async def rewarding_venue(db, *, is_on: bool = True, points: int = 50):
    venue, secret = await add_venue(db)
    venue.rewards_enabled = True
    await db.commit()
    await add_reward(db, venue.id, points=points, is_on=is_on)
    return venue, secret


async def test_the_scan_reply_says_when_a_reward_just_became_ready(
    db, bot_under_test, meta
) -> None:
    venue, secret = await rewarding_venue(db)
    customer = await add_customer(db)
    await visits(db, customer, venue, 4)  # 40 points: this Notch makes 50

    await receive(db, bot_under_test, customer.phone_e164, scan_text(venue, code_now(secret)))

    (text,) = meta.texts()
    assert text.startswith("Stamp added at Kahwa House!")
    line = replies.reward_ready_text("Free Cold Coffee")
    assert line in text
    assert text.index(line) < text.index("rank in your city")
    assert text.rsplit("\n", 1)[1].startswith("http")  # the link stays last


async def test_the_reward_line_is_not_repeated_at_later_visits(db, bot_under_test, meta) -> None:
    venue, secret = await rewarding_venue(db)
    customer = await add_customer(db)
    await visits(db, customer, venue, 5)  # already 50 before this Notch

    await receive(db, bot_under_test, customer.phone_e164, scan_text(venue, code_now(secret)))

    (text,) = meta.texts()
    assert text.startswith("Stamp added at Kahwa House!")
    assert "is ready for you here" not in text


@pytest.mark.parametrize(
    "case", ["paused reward", "rewards off", "not agreed yet"], ids=lambda case: case
)
async def test_no_reward_line_when_it_cannot_be_claimed_or_before_consent(
    db, bot_under_test, meta, case
) -> None:
    venue, secret = await rewarding_venue(db, is_on=case != "paused reward")
    if case == "rewards off":
        await switch_on(db, venue.id, on=False)
    customer = await add_customer(db, agreed=case != "not agreed yet")
    await visits(db, customer, venue, 4)

    await receive(db, bot_under_test, customer.phone_e164, scan_text(venue, code_now(secret)))

    assert meta.texts()[0].startswith("Stamp added at Kahwa House!")
    assert not any("is ready for you here" in text for text in meta.texts())
