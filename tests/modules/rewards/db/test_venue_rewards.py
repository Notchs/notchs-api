"""`/venue/rewards` on a real database: a venue's own rewards, totals only, every change audited."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.modules.audit.models import ActorType
from app.modules.rewards.models import MAX_PENDING, Reward, RewardStatus
from app.modules.scans.models import VisitStatus
from app.modules.venues.models import Venue
from tests.integration.test_leaderboards import ledger_visit, logged_in
from tests.integration.test_scan_bot import add_customer
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.rewards.db.helpers import add_reward, ago, audit_rows, switch_on, visits

pytestmark = pytest.mark.asyncio(loop_scope="session")

SUGGESTION = {"name": "Cold Coffee", "points_needed": 50, "cost_rupees": 35, "daily_limit": 20}


def error_code(response) -> str:
    return response.json()["error"]["code"]


async def test_everything_needs_a_venue_login(api: AsyncClient, db, redis) -> None:
    api.cookies.clear()
    calls = [
        ("GET", "/venue/rewards"),
        ("POST", "/venue/rewards"),
        ("PATCH", "/venue/rewards/RWD-00000000"),
        ("POST", "/venue/rewards/RWD-00000000/send-again"),
        ("POST", "/venue/rewards/access-request"),
    ]
    customer = await logged_in(api, db, redis, await add_customer(db))
    for method, path in calls:
        assert (await api.request(method, path)).status_code == 401, path
        assert (await api.request(method, path, cookies=customer)).status_code == 401, path


async def test_rewards_start_switched_off(api: AsyncClient, owner) -> None:
    response = await api.get("/venue/rewards", cookies=owner["cookies"])

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["rewards_enabled"] is False
    assert data["access_requested_at"] is None
    assert data["rules"] == {"points_per_visit": 10, "counted_visits_per_day": 1}
    assert data["rewards"] == []
    assert len(data["month"]) == 7 and data["month_name"]


async def test_no_suggestions_while_rewards_are_off(api: AsyncClient, owner) -> None:
    response = await api.post("/venue/rewards", json=SUGGESTION, cookies=owner["cookies"])

    assert response.status_code == 403
    assert error_code(response) == "rewards.not_enabled"


async def test_suggest_a_reward(api: AsyncClient, db, owner) -> None:
    await switch_on(db, owner["venue_id"])

    response = await api.post("/venue/rewards", json=SUGGESTION, cookies=owner["cookies"])

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["name"] == "Free Cold Coffee"
    assert (data["status"], data["is_on"]) == ("pending", False)
    assert (data["points_needed"], data["visits_needed"]) == (50, 5)
    assert (data["cost_rupees"], data["daily_limit"]) == (35, 20)
    assert data["review_note"] is None and data["sent_at"]
    (entry,) = await audit_rows(db, data["reward_code"])
    assert (entry.action, entry.actor_type) == ("reward.suggested", ActorType.VENUE_MEMBER)
    assert entry.actor_id is not None
    assert entry.after["points_needed"] == 50
    listed = (await api.get("/venue/rewards", cookies=owner["cookies"])).json()["data"]
    assert [r["reward_code"] for r in listed["rewards"]] == [data["reward_code"]]


async def test_points_must_be_one_of_the_options(api: AsyncClient, db, owner) -> None:
    await switch_on(db, owner["venue_id"])

    response = await api.post(
        "/venue/rewards", json=SUGGESTION | {"points_needed": 20}, cookies=owner["cookies"]
    )

    assert response.status_code == 422


async def test_at_most_five_waiting_for_approval(api: AsyncClient, db, owner) -> None:
    await switch_on(db, owner["venue_id"])
    for _ in range(MAX_PENDING):
        await add_reward(db, owner["venue_id"], RewardStatus.PENDING)
    await add_reward(db, owner["venue_id"], RewardStatus.LIVE)  # live ones don't count

    response = await api.post("/venue/rewards", json=SUGGESTION, cookies=owner["cookies"])

    assert response.status_code == 409
    assert error_code(response) == "rewards.too_many_pending"


async def test_switch_a_live_reward_on_and_off(api: AsyncClient, db, owner) -> None:
    await switch_on(db, owner["venue_id"])
    reward = await add_reward(db, owner["venue_id"])
    url = f"/venue/rewards/{reward.reward_code}"

    on = await api.patch(url, json={"is_on": True}, cookies=owner["cookies"])
    again = await api.patch(url, json={"is_on": True}, cookies=owner["cookies"])
    off = await api.patch(url, json={"is_on": False}, cookies=owner["cookies"])

    assert on.status_code == 200, on.text
    assert on.json()["data"]["is_on"] is True and on.json()["data"]["switched_at"]
    assert again.status_code == 200
    assert off.json()["data"]["is_on"] is False
    entries = await audit_rows(db, reward.reward_code)
    assert [(e.action, e.after) for e in entries] == [
        ("reward.switched", {"is_on": True}),
        ("reward.switched", {"is_on": False}),
    ]


@pytest.mark.parametrize("status", [RewardStatus.PENDING, RewardStatus.REJECTED])
async def test_only_live_rewards_switch(api: AsyncClient, db, owner, status) -> None:
    await switch_on(db, owner["venue_id"])
    reward = await add_reward(db, owner["venue_id"], status)

    response = await api.patch(
        f"/venue/rewards/{reward.reward_code}", json={"is_on": True}, cookies=owner["cookies"]
    )

    assert response.status_code == 409
    assert error_code(response) == "rewards.not_live"


async def test_switching_off_works_after_rewards_are_switched_off(
    api: AsyncClient, db, owner
) -> None:
    reward = await add_reward(db, owner["venue_id"], is_on=True)  # rewards off for the venue
    url = f"/venue/rewards/{reward.reward_code}"

    on = await api.patch(url, json={"is_on": True}, cookies=owner["cookies"])
    off = await api.patch(url, json={"is_on": False}, cookies=owner["cookies"])
    reward_on = await add_reward(db, owner["venue_id"])
    refused = await api.patch(
        f"/venue/rewards/{reward_on.reward_code}", json={"is_on": True}, cookies=owner["cookies"]
    )

    assert on.status_code == 200  # already on: nothing changes
    assert off.status_code == 200 and off.json()["data"]["is_on"] is False
    assert refused.status_code == 403
    assert error_code(refused) == "rewards.not_enabled"


async def test_send_a_turned_down_reward_again(api: AsyncClient, db, owner) -> None:
    await switch_on(db, owner["venue_id"])
    reward = await add_reward(db, owner["venue_id"], RewardStatus.REJECTED, points=30)

    response = await api.post(
        f"/venue/rewards/{reward.reward_code}/send-again",
        json=SUGGESTION | {"name": "Free Bun Maska", "points_needed": 80},
        cookies=owner["cookies"],
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["status"], data["name"], data["points_needed"]) == (
        "pending",
        "Free Bun Maska",
        80,
    )
    assert data["review_note"] is None and data["reviewed_at"] is None
    (entry,) = await audit_rows(db, reward.reward_code)
    assert entry.action == "reward.sent_again"
    assert entry.before["review_note"] == "Needs to be a menu item."
    assert entry.before["status"] == "rejected" and entry.after["status"] == "pending"


@pytest.mark.parametrize("status", [RewardStatus.PENDING, RewardStatus.LIVE])
async def test_only_turned_down_rewards_are_sent_again(api: AsyncClient, db, owner, status) -> None:
    await switch_on(db, owner["venue_id"])
    reward = await add_reward(db, owner["venue_id"], status)

    response = await api.post(
        f"/venue/rewards/{reward.reward_code}/send-again", json=SUGGESTION, cookies=owner["cookies"]
    )

    assert response.status_code == 409
    assert error_code(response) == "rewards.not_rejected"


async def test_another_venues_reward_is_not_found(api: AsyncClient, db, owner) -> None:
    await switch_on(db, owner["venue_id"])
    other, _ = await add_venue(db)
    theirs = await add_reward(db, other.id, RewardStatus.REJECTED)
    theirs_id, url = theirs.id, f"/venue/rewards/{theirs.reward_code}"

    switched = await api.patch(url, json={"is_on": True}, cookies=owner["cookies"])
    sent = await api.post(f"{url}/send-again", json=SUGGESTION, cookies=owner["cookies"])
    listed = (await api.get("/venue/rewards", cookies=owner["cookies"])).json()["data"]

    assert switched.status_code == 404 and sent.status_code == 404
    assert listed["rewards"] == []
    status = await db.scalar(select(Reward.status).where(Reward.id == theirs_id))
    assert status == RewardStatus.REJECTED


async def test_ask_for_early_access_once(api: AsyncClient, db, owner) -> None:
    first = await api.post("/venue/rewards/access-request", cookies=owner["cookies"])
    second = await api.post("/venue/rewards/access-request", cookies=owner["cookies"])

    assert first.status_code == 200, first.text
    asked_at = first.json()["data"]["access_requested_at"]
    assert asked_at is not None
    assert second.json()["data"]["access_requested_at"] == asked_at
    (entry,) = await audit_rows(db, owner["venue_code"])
    assert entry.action == "venue.rewards_requested"
    overview = (await api.get("/venue/rewards", cookies=owner["cookies"])).json()["data"]
    assert overview["access_requested_at"] == asked_at


async def test_this_months_numbers_from_real_visits(api: AsyncClient, db, owner) -> None:
    venue = await db.get(Venue, owner["venue_id"])
    await add_reward(db, venue.id, points=50, is_on=True)
    await add_reward(db, venue.id, points=80, is_on=True, name="Free Bun Maska")
    await add_reward(db, venue.id, RewardStatus.PENDING, points=30)  # not on: ignored
    regular, newcomer, removed = [await add_customer(db) for _ in range(3)]
    await visits(db, regular, venue, 4, start_days=40)  # 40 points, last month: 10 from 50
    await ledger_visit(db, newcomer, venue, 10, at=ago(minutes=5))  # 10 points, this month
    fraud = await ledger_visit(db, removed, venue, 10, at=ago(minutes=10))
    fraud.status, fraud.revoked_reason = VisitStatus.REVOKED, "Fake (test)"
    other, _ = await add_venue(db)
    await ledger_visit(db, newcomer, other, 10, at=ago(minutes=1))  # another place
    await db.commit()

    data = (await api.get("/venue/rewards", cookies=owner["cookies"])).json()["data"]

    assert data["this_month"] == {
        "visits": 1,
        "rewards_given": 0,
        "points_spent": 0,
        "points_earned": 10,
    }
    assert data["points_customers_hold"] == 50
    assert data["customers_close_to_reward"] == 1


async def test_venue_responses_never_say_who_a_customer_is(api: AsyncClient, db, owner) -> None:
    venue = await switch_on(db, owner["venue_id"])
    customer = await add_customer(db)
    customer.name = "Asha Patel"
    await db.commit()
    await visits(db, customer, venue, 3)
    reward = await add_reward(db, venue.id, points=30, is_on=True)

    responses = [
        await api.get("/venue/rewards", cookies=owner["cookies"]),
        await api.post("/venue/rewards", json=SUGGESTION, cookies=owner["cookies"]),
        await api.patch(
            f"/venue/rewards/{reward.reward_code}", json={"is_on": False}, cookies=owner["cookies"]
        ),
        await api.post("/venue/rewards/access-request", cookies=owner["cookies"]),
    ]

    for response in responses:
        assert response.status_code < 300, response.text
        body = response.text
        for secret in (customer.phone_e164, customer.phone_e164[3:], customer.handle, "Asha"):
            assert secret not in body
        for key in ("phone", "handle", "user_id", "customer_code"):
            assert f'"{key}"' not in body
