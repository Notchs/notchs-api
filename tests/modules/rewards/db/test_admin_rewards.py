"""`/admin/rewards` and `/admin/venues/{code}/rewards` on a real database: the Notchs team
reviews rewards (reviewers too) and switches rewards on for a venue (admins only)."""

from datetime import timedelta

import pytest
from httpx import AsyncClient

from app.modules.admin_users.models import AdminRole
from app.modules.audit.models import ActorType
from app.modules.rewards.models import RewardStatus
from tests.integration.test_admin import make_admin
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.rewards.db.helpers import add_reward, ago, audit_rows, switch_on

pytestmark = pytest.mark.asyncio(loop_scope="session")


def error_code(response) -> str:
    return response.json()["error"]["code"]


async def test_everything_needs_an_admin_login(api: AsyncClient, owner) -> None:
    api.cookies.clear()
    calls = [
        ("GET", "/admin/rewards"),
        ("POST", "/admin/rewards/RWD-00000000/approve"),
        ("POST", "/admin/rewards/RWD-00000000/turn-down"),
        ("GET", "/admin/rewards/access-requests"),
        ("PATCH", f"/admin/venues/{owner['venue_code']}/rewards"),
    ]
    for method, path in calls:
        assert (await api.request(method, path)).status_code == 401, path
        venue_login = await api.request(method, path, cookies=owner["cookies"])
        assert venue_login.status_code == 401, path


async def test_pending_rewards_oldest_first_with_their_venue(
    api: AsyncClient, db, admin_cookies
) -> None:
    venue, _ = await add_venue(db, name="Test Cafe Rewards")
    newer = await add_reward(db, venue.id, RewardStatus.PENDING, sent_at=ago(hours=1))
    older = await add_reward(db, venue.id, RewardStatus.PENDING, sent_at=ago(days=2))
    await add_reward(db, venue.id, RewardStatus.LIVE)

    response = await api.get("/admin/rewards?size=100", cookies=admin_cookies)

    assert response.status_code == 200, response.text
    items = response.json()["data"]["items"]
    codes = [row["reward_code"] for row in items]
    assert codes.index(older.reward_code) < codes.index(newer.reward_code)
    row = items[codes.index(older.reward_code)]
    assert (row["venue_code"], row["venue_name"]) == (venue.venue_code, "Test Cafe Rewards")
    assert row["status"] == "pending" and row["venue_rewards_enabled"] is False
    assert all(row["status"] == "pending" for row in items)


async def test_approve_makes_it_live_and_off(api: AsyncClient, db, owner, admin_cookies) -> None:
    code = (await add_reward(db, owner["venue_id"], RewardStatus.PENDING)).reward_code
    url = f"/admin/rewards/{code}/approve"

    response = await api.post(url, cookies=admin_cookies)
    again = await api.post(url, cookies=admin_cookies)  # rolls back: nothing loaded is used after

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["status"], data["is_on"]) == ("live", False)
    assert data["reviewed_at"] and data["review_note"] is None
    assert again.status_code == 409
    assert error_code(again) == "rewards.not_pending"
    (entry,) = await audit_rows(db, code)
    assert (entry.action, entry.actor_type) == ("reward.approved", ActorType.ADMIN)
    assert entry.after == {"status": "live"}
    listed = await api.get("/admin/rewards?status=live&size=100", cookies=admin_cookies)
    assert code in [r["reward_code"] for r in listed.json()["data"]["items"]]


async def test_turn_down_needs_a_note_the_venue_sees(
    api: AsyncClient, db, owner, admin_cookies
) -> None:
    reward = await add_reward(db, owner["venue_id"], RewardStatus.PENDING, points=30)
    url = f"/admin/rewards/{reward.reward_code}/turn-down"
    note = "Rewards need to be a real menu item worth ₹30 or more."

    no_note = await api.post(url, json={"review_note": "  "}, cookies=admin_cookies)
    too_long = await api.post(url, json={"review_note": "x" * 301}, cookies=admin_cookies)
    response = await api.post(url, json={"review_note": note}, cookies=admin_cookies)

    assert no_note.status_code == 422 and too_long.status_code == 422
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "rejected"
    (entry,) = await audit_rows(db, reward.reward_code)
    assert entry.action == "reward.turned_down" and entry.after["review_note"] == note
    seen = (await api.get("/venue/rewards", cookies=owner["cookies"])).json()["data"]["rewards"]
    assert (seen[0]["status"], seen[0]["review_note"]) == ("rejected", note)


async def test_unknown_reward(api: AsyncClient, admin_cookies) -> None:
    response = await api.post("/admin/rewards/RWD-00000000/approve", cookies=admin_cookies)

    assert response.status_code == 404
    assert error_code(response) == "rewards.not_found"


async def test_reviewers_review_but_do_not_switch_venues(api: AsyncClient, db, redis, owner):
    reviewer = await make_admin(db, redis, api, role=AdminRole.REVIEWER)
    approve = await add_reward(db, owner["venue_id"], RewardStatus.PENDING)
    turn_down = await add_reward(db, owner["venue_id"], RewardStatus.PENDING)

    approved = await api.post(f"/admin/rewards/{approve.reward_code}/approve", cookies=reviewer)
    turned_down = await api.post(
        f"/admin/rewards/{turn_down.reward_code}/turn-down",
        json={"review_note": "Not a menu item."},
        cookies=reviewer,
    )
    requests = await api.get("/admin/rewards/access-requests", cookies=reviewer)
    switched = await api.patch(
        f"/admin/venues/{owner['venue_code']}/rewards",
        json={"rewards_enabled": True},
        cookies=reviewer,
    )

    assert approved.status_code == 200 and turned_down.status_code == 200
    assert requests.status_code == 403 and switched.status_code == 403


async def test_access_requests_until_switched_on(
    api: AsyncClient, db, owner, admin_cookies
) -> None:
    await api.post("/venue/rewards/access-request", cookies=owner["cookies"])
    already_on, _ = await add_venue(db)
    already_on.rewards_requested_at = ago(days=1)
    await switch_on(db, already_on.id)

    before = await api.get("/admin/rewards/access-requests?size=100", cookies=admin_cookies)
    switched = await api.patch(
        f"/admin/venues/{owner['venue_code']}/rewards",
        json={"rewards_enabled": True},
        cookies=admin_cookies,
    )
    after = await api.get("/admin/rewards/access-requests?size=100", cookies=admin_cookies)

    asked = [row["venue_code"] for row in before.json()["data"]["items"]]
    assert owner["venue_code"] in asked and already_on.venue_code not in asked
    assert switched.status_code == 200, switched.text
    assert switched.json()["data"]["rewards_enabled"] is True
    assert switched.json()["data"]["access_requested_at"] is not None
    assert owner["venue_code"] not in [r["venue_code"] for r in after.json()["data"]["items"]]


async def test_switch_rewards_on_and_off_for_a_venue(
    api: AsyncClient, db, owner, admin_cookies
) -> None:
    url = f"/admin/venues/{owner['venue_code']}/rewards"

    on = await api.patch(url, json={"rewards_enabled": True}, cookies=admin_cookies)
    again = await api.patch(url, json={"rewards_enabled": True}, cookies=admin_cookies)
    suggested = await api.post(
        "/venue/rewards",
        json={"name": "Masala Chai", "points_needed": 30},
        cookies=owner["cookies"],
    )
    off = await api.patch(url, json={"rewards_enabled": False}, cookies=admin_cookies)
    refused = await api.post(
        "/venue/rewards",
        json={"name": "Masala Chai", "points_needed": 30},
        cookies=owner["cookies"],
    )

    assert on.status_code == 200 and again.status_code == 200
    assert suggested.status_code == 201, suggested.text
    assert off.json()["data"]["rewards_enabled"] is False
    assert refused.status_code == 403
    entries = await audit_rows(db, owner["venue_code"])
    assert [(e.action, e.after) for e in entries] == [
        ("venue.rewards_switched", {"rewards_enabled": True}),
        ("venue.rewards_switched", {"rewards_enabled": False}),
    ]
    # The audit entry carries the request it came from.
    assert all(e.request_id and e.ip_address for e in entries)
    assert entries[1].created_at - entries[0].created_at < timedelta(minutes=1)


async def test_unknown_venue(api: AsyncClient, admin_cookies) -> None:
    response = await api.patch(
        "/admin/venues/VEN-00000000/rewards", json={"rewards_enabled": True}, cookies=admin_cookies
    )

    assert response.status_code == 404
