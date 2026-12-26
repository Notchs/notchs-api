"""Reward claims for the team (`GET /admin/redemptions`, `GET /admin/venues/{code}/redemptions`)
on a real database: view only, customers by @handle, never the code or a phone number."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin_users.models import AdminRole
from app.modules.rewards.models import Redemption, Reward
from app.modules.users.models import User
from tests.integration.test_admin import make_admin
from tests.integration.test_scan_bot import add_customer
from tests.modules.rewards.db.helpers import add_reward

pytestmark = pytest.mark.asyncio(loop_scope="session")


def ago(**delta: float) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


async def claim(
    db: AsyncSession,
    customer: User,
    reward: Reward,
    status: str,
    *,
    reason: str | None = None,
    at: datetime | None = None,
    points: int = 50,
) -> Redemption:
    """A claim written straight to the table. A waiting one runs out 10 minutes after `at`."""
    at = at or ago(minutes=30)
    row = Redemption(
        venue_id=reward.venue_id,
        reward_id=reward.id,
        user_id=customer.id,
        code=f"{uuid.uuid4().int % 10000:04d}",
        points=points,
        status=status,
        expires_at=at + timedelta(minutes=10),
        guest_number=1,
        visit_number_here=3,
        customer_since=(at - timedelta(days=20)).date(),
        balance_before=60,
        reject_reason=reason,
        closed_at=None if status == "waiting" else at + timedelta(minutes=2),
        created_at=at,
    )
    db.add(row)
    await db.commit()
    return row


async def test_every_claim_with_totals_by_handle_never_the_code(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    coffee = await add_reward(db, owner["venue_id"], name="Free coffee")
    coffee.cost_rupees = 120
    cookie = await add_reward(db, owner["venue_id"], name="Cookie")
    riya, arjun, meera = await add_customer(db), await add_customer(db), await add_customer(db)
    handles = {"riya": riya.handle, "arjun": arjun.handle, "meera": meera.handle}
    phones = [riya.phone_e164, arjun.phone_e164, meera.phone_e164]
    given = await claim(db, riya, coffee, "given", at=ago(hours=1))
    await claim(db, arjun, coffee, "given", at=ago(hours=2))
    await claim(db, riya, cookie, "given", at=ago(hours=3), points=30)
    await claim(db, arjun, cookie, "rejected", reason="person", at=ago(hours=4))
    # Waiting in the table, but its 10 minutes are over.
    ran_out = await claim(db, meera, coffee, "waiting", at=ago(minutes=40))
    ran_out_at, code = ran_out.expires_at, given.code

    response = await api.get("/admin/redemptions", cookies=admin_cookies)

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["totals"] == {
        "claimed": 5,
        "waiting": 0,
        "given": 3,
        "rejected": 1,
        "rejected_by_reason": {"person": 1},
        "expired": 1,
        "cancelled": 0,
        "points_given": 130,
        "cost_rupees_given": 240,
        "given_without_cost": 1,
    }
    assert data["total"] == 5
    first = data["items"][0]
    assert (first["status"], first["customer_handle"]) == ("expired", handles["meera"])
    assert datetime.fromisoformat(first["closed_at"]) == ran_out_at
    assert first["venue_code"] == owner["venue_code"]
    assert [i["reward_name"] for i in data["items"]] == [
        "Free coffee",
        "Free coffee",
        "Free coffee",
        "Cookie",
        "Cookie",
    ]
    assert "code" not in first
    assert f'"{code}"' not in response.text
    for number in phones:
        assert number not in response.text and number[3:] not in response.text


async def test_filters_by_result_venue_customer_and_dates(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    reward = await add_reward(db, owner["venue_id"])
    riya, arjun = await add_customer(db), await add_customer(db)
    riya_handle = riya.handle
    await claim(db, riya, reward, "given", at=ago(days=1))
    await claim(db, arjun, reward, "rejected", reason="stock", at=ago(days=2))
    await claim(db, riya, reward, "given", at=ago(days=40))

    def get(**params):
        return api.get("/admin/redemptions", params=params, cookies=admin_cookies)

    refused = (await get(status="rejected")).json()["data"]
    mine = (await get(handle=f"@{riya_handle}")).json()["data"]
    here = (await get(venue_code=owner["venue_code"])).json()["data"]
    elsewhere = (await get(venue_code="VEN-ZZZZZZZZ")).json()["data"]
    older = (await get(since=(ago(days=45)).date().isoformat())).json()["data"]
    backwards = await get(since="2026-12-20", until="2026-12-01")
    too_long = await get(since="2025-01-01", until="2026-12-01")

    # The result filter narrows the list, never the totals.
    assert [i["status"] for i in refused["items"]] == ["rejected"]
    assert refused["totals"]["claimed"] == 2
    assert [i["customer_handle"] for i in mine["items"]] == [riya_handle]
    assert here["total"] == 2
    assert elsewhere["total"] == 0
    assert older["total"] == 3
    assert backwards.status_code == 422
    assert backwards.json()["error"]["code"] == "admin.range_invalid"
    assert too_long.status_code == 422


async def test_a_deleted_customer_shows_no_handle(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    reward = await add_reward(db, owner["venue_id"])
    customer = await add_customer(db)
    handle = customer.handle
    await claim(db, customer, reward, "given")
    customer.deleted_at = datetime.now(UTC)
    await db.commit()

    response = await api.get("/admin/redemptions", cookies=admin_cookies)

    (item,) = response.json()["data"]["items"]
    assert item["customer_handle"] is None
    assert handle not in response.text


async def test_a_venues_last_30_days_with_warning_signs(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    reward = await add_reward(db, owner["venue_id"])
    customers = [await add_customer(db) for _ in range(9)]
    for n, person in enumerate(customers[:3]):
        await claim(db, person, reward, "rejected", reason="person", at=ago(days=n + 1))
    await claim(db, customers[3], reward, "given", at=ago(days=1))
    for n, person in enumerate(customers[4:9]):
        await claim(db, person, reward, "expired", at=ago(days=n + 1))
    # Older than 30 days: not counted.
    await claim(db, customers[0], reward, "given", at=ago(days=35))

    response = await api.get(
        f"/admin/venues/{owner['venue_code']}/redemptions", cookies=admin_cookies
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["venue_code"] == owner["venue_code"]
    assert (data["totals"]["claimed"], data["totals"]["given"]) == (9, 1)
    assert [(w["kind"], w["count"]) for w in data["warnings"]] == [
        ("shared_codes", 3),
        ("many_expired", 5),
    ]
    assert all(w["message"] for w in data["warnings"])


async def test_no_warnings_for_a_few_ordinary_claims(
    api: AsyncClient, db: AsyncSession, owner, admin_cookies
) -> None:
    reward = await add_reward(db, owner["venue_id"])
    customers = [await add_customer(db) for _ in range(4)]
    await claim(db, customers[0], reward, "rejected", reason="person")
    await claim(db, customers[1], reward, "expired")
    await claim(db, customers[2], reward, "given")
    await claim(db, customers[3], reward, "given")

    data = (
        await api.get(f"/admin/venues/{owner['venue_code']}/redemptions", cookies=admin_cookies)
    ).json()["data"]
    unknown = await api.get("/admin/venues/VEN-ZZZZZZZZ/redemptions", cookies=admin_cookies)

    assert data["warnings"] == []
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "admin.venue_not_found"


async def test_a_new_module_waits_for_its_tick(
    api: AsyncClient, db: AsyncSession, redis, owner, admin_cookies
) -> None:
    reviewer = await make_admin(db, redis, api, AdminRole.REVIEWER)
    api.cookies.clear()

    before = await api.get("/admin/redemptions", cookies=reviewer)
    venue = await api.get(f"/admin/venues/{owner['venue_code']}/redemptions", cookies=reviewer)
    roles = (await api.get("/admin/roles", cookies=admin_cookies)).json()["data"]
    role = next(r for r in roles if r["name"] == "Reviewer")
    await api.put(
        f"/admin/roles/{role['admin_role_code']}/permissions",
        json={"permissions": [*role["permissions"], "redemptions.view"]},
        cookies=admin_cookies,
    )
    api.cookies.clear()
    after = await api.get("/admin/redemptions", cookies=reviewer)

    assert before.status_code == 403
    assert before.json()["error"]["code"] == "admin.permission_denied"
    assert venue.status_code == 403
    assert after.status_code == 200
