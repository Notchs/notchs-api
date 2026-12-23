"""Claiming a reward (`/me/rewards/{code}/claim`) and checking its code at the counter
(`/venue/redemptions`) on a real database."""

from datetime import datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from app.common.time import ist_date
from app.modules.audit.models import ActorType
from app.modules.rewards import redemptions
from app.modules.rewards.models import Redemption, RedemptionStatus, Reward, RewardStatus
from app.modules.rewards.redemptions import WRONG_CODES_PER_LOGIN, WRONG_CODES_PER_VENUE
from app.modules.rewards.repository import RewardRepository
from app.modules.scans.models import Visit
from app.modules.venues.models import VenueStatus
from tests.integration.test_admin import make_admin
from tests.integration.test_counter import owner as other_owner  # noqa: F401
from tests.integration.test_leaderboards import ledger_visit, logged_in
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.rewards.db.helpers import (
    add_reward,
    ago,
    audit_rows,
    live_place,
    regular,
    switch_on,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


def error_code(response) -> str:
    return response.json()["error"]["code"]


@pytest.fixture
async def place(api: AsyncClient, db, redis, owner):
    """A live place with rewards on, a 50-point reward switched on, and a customer with 5
    Notchs there (50 points), the last one today."""
    venue = await live_place(db, owner["venue_id"])
    reward = await add_reward(db, venue.id, points=50, is_on=True)
    customer = await regular(db, venue, 5)
    return {
        "venue": venue,
        "venue_id": venue.id,
        "staff": owner["cookies"],
        "reward": reward.reward_code,
        "customer": customer,
        "customer_id": customer.id,
        "me": await logged_in(api, db, redis, customer),
    }


async def claim(api: AsyncClient, place, reward_code: str | None = None, cookies=None):
    code = reward_code or place["reward"]
    return await api.post(f"/me/rewards/{code}/claim", cookies=cookies or place["me"])


async def check(api: AsyncClient, place, code: str, cookies=None):
    return await api.post(
        "/venue/redemptions/check", json={"code": code}, cookies=cookies or place["staff"]
    )


async def overview(api: AsyncClient, place) -> dict:
    return (await api.get("/venue/rewards", cookies=place["staff"])).json()["data"]


# --- claiming ---------------------------------------------------------------------------------


async def test_claim_locks_the_points_and_gives_a_code(api: AsyncClient, db, place) -> None:
    response = await claim(api, place)

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert len(data["code"]) == 4 and data["code"].isdigit()
    assert data["redemption_code"].startswith("RDM-")
    assert (data["status"], data["points"], data["reward_name"]) == (
        "waiting",
        50,
        "Free Cold Coffee",
    )
    assert data["venue_code"] == place["venue"].venue_code
    assert data["expires_at"] > data["claimed_at"]
    assert (await overview(api, place))["points_customers_hold"] == 0  # 50 locked
    (entry,) = await audit_rows(db, data["redemption_code"])
    assert (entry.action, entry.actor_type) == ("redemption.claimed", ActorType.USER)


async def test_a_second_tap_gets_the_same_code(api: AsyncClient, db, place) -> None:
    first = await claim(api, place)
    second = await claim(api, place)
    other = await add_reward(db, place["venue_id"], points=30, is_on=True, name="Free Chai")
    third = await claim(api, place, other.reward_code)

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["data"]["code"] == first.json()["data"]["code"]
    assert third.status_code == 409
    assert error_code(third) == "rewards.code_waiting"


async def test_a_waiting_code_still_shows_after_the_reward_is_paused(
    api: AsyncClient, db, place
) -> None:
    first = await claim(api, place)
    await db.execute(
        update(Reward).where(Reward.reward_code == place["reward"]).values(is_on=False)
    )
    await db.commit()

    again = await claim(api, place)

    assert again.status_code == 200, again.text
    assert again.json()["data"]["code"] == first.json()["data"]["code"]


async def test_not_enough_points(api: AsyncClient, db, place) -> None:
    big = await add_reward(db, place["venue_id"], points=80, is_on=True, name="Free Bun Maska")

    response = await claim(api, place, big.reward_code)

    assert response.status_code == 409
    assert error_code(response) == "rewards.not_enough_points"


async def test_a_notch_there_today_is_needed(api: AsyncClient, db, redis, place) -> None:
    from_home = await regular(db, place["venue"], 5, today=False)

    response = await claim(api, place, cookies=await logged_in(api, db, redis, from_home))

    assert response.status_code == 409
    assert error_code(response) == "rewards.notch_today_needed"


async def test_points_only_count_at_their_own_place(api: AsyncClient, db, redis, place) -> None:
    # 5 Notchs elsewhere and 1 here today: 10 points here, not 60.
    elsewhere = await regular(db, place["venue"], 0)
    other, _ = await add_venue(db)
    for n in range(5):
        await ledger_visit(db, elsewhere, other, 10, at=ago(days=n + 1))
    await ledger_visit(db, elsewhere, place["venue"], 10, at=ago(seconds=30))
    await db.commit()

    response = await claim(api, place, cookies=await logged_in(api, db, redis, elsewhere))

    assert response.status_code == 409
    assert error_code(response) == "rewards.not_enough_points"


async def test_no_claims_while_rewards_are_off(api: AsyncClient, db, place) -> None:
    await switch_on(db, place["venue_id"], on=False)

    response = await claim(api, place)

    assert response.status_code == 409
    assert error_code(response) == "rewards.place_unavailable"


async def test_no_claims_while_the_place_is_paused(api: AsyncClient, db, place) -> None:
    place["venue"].status = VenueStatus.PAUSED
    await db.commit()

    response = await claim(api, place)

    assert response.status_code == 409
    assert error_code(response) == "rewards.place_unavailable"


@pytest.mark.parametrize("status", [RewardStatus.PENDING, RewardStatus.REJECTED])
async def test_unapproved_rewards_cannot_be_claimed(api: AsyncClient, db, place, status) -> None:
    unapproved = await add_reward(db, place["venue_id"], status, points=30)

    response = await claim(api, place, unapproved.reward_code)

    assert response.status_code == 404
    assert error_code(response) == "rewards.not_found"


async def test_a_paused_reward_cannot_be_claimed(api: AsyncClient, db, place) -> None:
    paused = await add_reward(db, place["venue_id"], points=30, is_on=False)

    response = await claim(api, place, paused.reward_code)

    assert response.status_code == 409
    assert error_code(response) == "rewards.paused"


async def test_daily_limit(api: AsyncClient, db, redis, place) -> None:
    limited = await add_reward(db, place["venue_id"], points=30, is_on=True, name="Free Chai")
    limited.daily_limit = 1
    await db.commit()
    code = limited.reward_code
    second = await regular(db, place["venue"], 3)
    second_me = await logged_in(api, db, redis, second)

    first = await claim(api, place, code)
    refused = await claim(api, place, code, cookies=second_me)
    await api.post(
        f"/venue/redemptions/{first.json()['data']['redemption_code']}/reject",
        json={"reason": "changed_mind"},
        cookies=place["staff"],
    )
    after_reject = await claim(api, place, code, cookies=second_me)

    assert first.status_code == 201
    assert refused.status_code == 409
    assert error_code(refused) == "rewards.daily_limit_reached"
    assert after_reject.status_code == 201  # a rejected claim doesn't use up the limit


async def test_codes_never_clash_at_one_place(api: AsyncClient, db, redis, place, monkeypatch):
    first = (await claim(api, place)).json()["data"]["code"]
    second_customer = await regular(db, place["venue"], 5)
    # The next customer draws the same code twice before another. The first draw is seen as
    # taken; for the second, the check is skipped so the database's unique index refuses it.
    draws = iter([first, first, "9999" if first != "9999" else "8888"])
    monkeypatch.setattr(redemptions, "new_code", lambda: next(draws))
    real_waiting_at = RewardRepository.waiting_at
    calls = {"n": 0}

    async def blind_once(self, venue_id, now):
        calls["n"] += 1
        return [] if calls["n"] == 1 else await real_waiting_at(self, venue_id, now)

    monkeypatch.setattr(RewardRepository, "waiting_at", blind_once)

    response = await claim(api, place, cookies=await logged_in(api, db, redis, second_customer))

    assert response.status_code == 201, response.text
    assert response.json()["data"]["code"] != first
    assert next(draws, None) is None  # all three draws used: the database refused one


# --- at the counter ---------------------------------------------------------------------------


async def test_a_valid_code_shows_what_to_hand_over(api: AsyncClient, place) -> None:
    claimed = (await claim(api, place)).json()["data"]

    response = await check(api, place, claimed["code"])

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["result"] == "valid"
    shown = data["redemption"]
    assert shown["redemption_code"] == claimed["redemption_code"]
    assert (shown["reward_name"], shown["points"]) == ("Free Cold Coffee", 50)
    assert (shown["balance_before"], shown["balance_after"]) == (50, 0)
    assert (shown["visit_number_here"], shown["guest_number"]) == (5, 1)
    assert shown["customer_since"] == ist_date(ago(days=4)).isoformat()
    assert shown["status"] == "waiting"


async def test_give_spends_the_points_once(api: AsyncClient, db, place) -> None:
    claimed = (await claim(api, place)).json()["data"]
    url = f"/venue/redemptions/{claimed['redemption_code']}"

    given = await api.post(f"{url}/give", cookies=place["staff"])
    again = await api.post(f"{url}/give", cookies=place["staff"])
    reject_after = await api.post(f"{url}/reject", json={"reason": "stock"}, cookies=place["staff"])
    mine = await api.get(f"/me/redemptions/{claimed['redemption_code']}", cookies=place["me"])
    numbers = await overview(api, place)
    after = await check(api, place, claimed["code"])

    assert given.status_code == 200, given.text
    assert given.json()["data"]["status"] == "given"
    assert again.status_code == 200 and again.json()["data"]["status"] == "given"
    assert reject_after.status_code == 409
    assert error_code(reject_after) == "rewards.code_closed"
    assert mine.json()["data"]["status"] == "given"
    assert numbers["this_month"]["rewards_given"] == 1
    assert numbers["this_month"]["points_spent"] == 50
    assert numbers["rewards"][0]["given_this_month"] == 1
    assert numbers["points_customers_hold"] == 0
    assert after.json()["data"]["result"] == "unknown"  # a used code doesn't work again
    entries = await audit_rows(db, claimed["redemption_code"])
    assert [e.action for e in entries] == ["redemption.claimed", "redemption.given"]
    assert entries[1].actor_type == ActorType.VENUE_MEMBER


async def test_reject_returns_the_points(api: AsyncClient, db, place) -> None:
    claimed = (await claim(api, place)).json()["data"]
    url = f"/venue/redemptions/{claimed['redemption_code']}"

    bad_reason = await api.post(f"{url}/reject", json={"reason": "rude"}, cookies=place["staff"])
    rejected = await api.post(f"{url}/reject", json={"reason": "stock"}, cookies=place["staff"])
    again = await api.post(f"{url}/reject", json={"reason": "other"}, cookies=place["staff"])
    give_after = await api.post(f"{url}/give", cookies=place["staff"])
    mine = await api.get(f"/me/redemptions/{claimed['redemption_code']}", cookies=place["me"])

    assert bad_reason.status_code == 422
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["data"]["reject_reason"] == "stock"
    assert again.status_code == 200 and again.json()["data"]["reject_reason"] == "stock"
    assert give_after.status_code == 409
    assert (mine.json()["data"]["status"], mine.json()["data"]["reject_reason"]) == (
        "rejected",
        "stock",
    )
    assert (await overview(api, place))["points_customers_hold"] == 50
    (_, entry) = await audit_rows(db, claimed["redemption_code"])
    assert entry.action == "redemption.rejected" and entry.after["reject_reason"] == "stock"


async def test_an_unused_code_expires_and_the_points_come_back(api: AsyncClient, db, place):
    claimed = (await claim(api, place)).json()["data"]
    await db.execute(
        update(Redemption)
        .where(Redemption.redemption_code == claimed["redemption_code"])
        .values(expires_at=ago(minutes=1))
    )
    await db.commit()

    checked = await check(api, place, claimed["code"])
    give = await api.post(
        f"/venue/redemptions/{claimed['redemption_code']}/give", cookies=place["staff"]
    )
    mine = await api.get(f"/me/redemptions/{claimed['redemption_code']}", cookies=place["me"])
    held = (await overview(api, place))["points_customers_hold"]
    fresh = await claim(api, place)

    assert checked.json()["data"]["result"] == "expired"
    assert checked.json()["data"]["redemption"]["status"] == "expired"
    assert give.status_code == 409
    assert error_code(give) == "rewards.code_expired"
    assert mine.json()["data"]["status"] == "expired"
    assert held == 50
    assert fresh.status_code == 201
    assert fresh.json()["data"]["redemption_code"] != claimed["redemption_code"]
    stored = await db.scalar(
        select(Redemption.status).where(Redemption.redemption_code == claimed["redemption_code"])
    )
    assert stored == RedemptionStatus.EXPIRED


async def test_a_code_works_only_at_its_own_place(
    api: AsyncClient,
    db,
    place,
    other_owner,  # noqa: F811
) -> None:
    claimed = (await claim(api, place)).json()["data"]
    other = other_owner["cookies"]

    checked = await check(api, place, claimed["code"], cookies=other)
    given = await api.post(f"/venue/redemptions/{claimed['redemption_code']}/give", cookies=other)

    assert checked.json()["data"] == {"result": "unknown", "redemption": None}
    assert given.status_code == 404
    status = await db.scalar(
        select(Redemption.status).where(Redemption.redemption_code == claimed["redemption_code"])
    )
    assert status == RedemptionStatus.WAITING


async def test_wrong_codes_are_limited(api: AsyncClient, db, redis, place) -> None:
    claimed = (await claim(api, place)).json()["data"]
    wrong = "0000" if claimed["code"] != "0000" else "1111"

    answers = [await check(api, place, wrong) for _ in range(WRONG_CODES_PER_LOGIN)]
    blocked = await check(api, place, claimed["code"])  # even a right code waits now

    assert all(a.json()["data"]["result"] == "unknown" for a in answers)
    assert blocked.status_code == 429
    assert error_code(blocked) == "rewards.too_many_wrong_codes"


async def test_wrong_codes_are_limited_per_place(api: AsyncClient, redis, place) -> None:
    await redis.set(f"rl:reward_code:venue:{place['venue_id']}", WRONG_CODES_PER_VENUE)

    response = await check(api, place, "1234")

    assert response.status_code == 429


async def test_an_expired_real_code_is_not_a_wrong_guess(api: AsyncClient, db, redis, place):
    claimed = (await claim(api, place)).json()["data"]
    await db.execute(
        update(Redemption)
        .where(Redemption.redemption_code == claimed["redemption_code"])
        .values(expires_at=ago(minutes=1))
    )
    await db.commit()

    for _ in range(WRONG_CODES_PER_LOGIN + 1):
        assert (await check(api, place, claimed["code"])).json()["data"]["result"] == "expired"


async def test_todays_list_newest_first(api: AsyncClient, db, redis, place) -> None:
    first = (await claim(api, place)).json()["data"]
    await api.post(f"/venue/redemptions/{first['redemption_code']}/give", cookies=place["staff"])
    second_customer = await regular(db, place["venue"], 5)
    second = (
        await claim(api, place, cookies=await logged_in(api, db, redis, second_customer))
    ).json()["data"]

    data = (await api.get("/venue/redemptions", cookies=place["staff"])).json()["data"]

    codes = [row["redemption_code"] for row in data["redemptions"]]
    assert codes == [second["redemption_code"], first["redemption_code"]]
    assert data["waiting_count"] == 1
    assert [row["guest_number"] for row in data["redemptions"]] == [2, 1]


async def test_customers_see_only_their_own_claims(api: AsyncClient, db, redis, place) -> None:
    claimed = (await claim(api, place)).json()["data"]
    stranger = await regular(db, place["venue"], 1)

    response = await api.get(
        f"/me/redemptions/{claimed['redemption_code']}",
        cookies=await logged_in(api, db, redis, stranger),
    )

    assert response.status_code == 404


async def test_removing_the_notch_cancels_the_waiting_code(
    api: AsyncClient, db, redis, place
) -> None:
    claimed = (await claim(api, place)).json()["data"]
    today = await db.scalar(
        select(Visit).where(Visit.user_id == place["customer_id"]).order_by(Visit.visited_at.desc())
    )
    admin = await make_admin(db, redis, api)

    removed = await api.post(
        f"/admin/venues/{place['venue'].venue_code}/notchs/{today.notch_no}/revoke",
        json={"reason": "Fake visit (test)"},
        cookies=admin,
    )
    mine = await api.get(f"/me/redemptions/{claimed['redemption_code']}", cookies=place["me"])
    checked = await check(api, place, claimed["code"])

    assert removed.status_code == 200, removed.text
    assert mine.json()["data"]["status"] == "cancelled"
    assert checked.json()["data"]["result"] == "unknown"
    assert (await overview(api, place))["points_customers_hold"] == 40


async def test_a_removed_notch_after_spending_shows_zero_not_a_debt(
    api: AsyncClient, db, redis, place
) -> None:
    claimed = (await claim(api, place)).json()["data"]
    await api.post(f"/venue/redemptions/{claimed['redemption_code']}/give", cookies=place["staff"])
    oldest = await db.scalar(
        select(Visit).where(Visit.user_id == place["customer_id"]).order_by(Visit.visited_at)
    )
    admin = await make_admin(db, redis, api)
    await api.post(
        f"/admin/venues/{place['venue'].venue_code}/notchs/{oldest.notch_no}/revoke",
        json={"reason": "Fake visit (test)"},
        cookies=admin,
    )

    assert (await overview(api, place))["points_customers_hold"] == 0  # -10 shows as 0


async def test_venue_answers_never_say_who_the_customer_is(api: AsyncClient, db, place) -> None:
    customer = place["customer"]
    customer.name = "Asha Patel"
    await db.commit()
    phone, handle = customer.phone_e164, customer.handle
    claimed = (await claim(api, place)).json()["data"]
    url = f"/venue/redemptions/{claimed['redemption_code']}"

    responses = [
        await check(api, place, claimed["code"]),
        await api.get("/venue/redemptions", cookies=place["staff"]),
        await api.post(f"{url}/give", cookies=place["staff"]),
        await api.get("/venue/rewards", cookies=place["staff"]),
    ]

    for response in responses:
        assert response.status_code == 200, response.text
        for secret in (phone, phone[3:], handle, "Asha"):
            assert secret not in response.text
        for key in ("phone", "handle", "user_id", "customer_code", "venue_name"):
            assert f'"{key}"' not in response.text


async def test_codes_last_ten_minutes(api: AsyncClient, place) -> None:
    data = (await claim(api, place)).json()["data"]
    claimed_at = datetime.fromisoformat(data["claimed_at"])
    expires_at = datetime.fromisoformat(data["expires_at"])

    # `claimed_at` is the database's time when the test's transaction began, a little earlier.
    assert timedelta(minutes=9) < expires_at - claimed_at <= timedelta(minutes=10, seconds=30)
