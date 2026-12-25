"""Claims and counter decisions arriving at the same moment, on separate connections that really
commit (like tests/integration/test_scan_races.py)."""

import asyncio
import uuid
from itertools import count

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.common.exceptions import AppException
from app.modules.audit.models import ActorType, AuditLog
from app.modules.audit.service import Actor
from app.modules.rewards import redemptions
from app.modules.rewards.exceptions import (
    CodeClosedException,
    CodeWaitingException,
    DailyLimitReachedException,
)
from app.modules.rewards.models import Redemption, RedemptionRejectReason, Reward, RewardStatus
from app.modules.rewards.redemptions import RedemptionService
from app.modules.users.models import User
from app.modules.venues.models import VenueMember
from tests.integration.test_leaderboards import ledger_visit
from tests.integration.test_scan_bot import add_customer
from tests.integration.test_scan_pipeline import add_venue
from tests.modules.rewards.db.helpers import ago

pytestmark = pytest.mark.asyncio(loop_scope="session")


@pytest.fixture
def sessions(db_engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(db_engine, expire_on_commit=False, autoflush=False)


async def setup(sessions, customers: int = 1) -> dict:
    """A live place with rewards on: two 50-point rewards, a 30-point one limited to 1 a day,
    a venue login, and customers with 5 Notchs there (the last one today)."""
    async with sessions() as session:
        venue, _ = await add_venue(session, name="Test Cafe Races")
        venue.rewards_enabled = True
        member = VenueMember(
            venue_id=venue.id, phone_e164="+919800000002", name="Test", email=f"{uuid.uuid4()}@t.in"
        )
        session.add(member)
        rewards = [
            Reward(venue_id=venue.id, name=f"Free Item {n}", points_needed=points,
                   status=RewardStatus.LIVE, is_on=True, sent_at=ago(days=1), daily_limit=limit)
            for n, (points, limit) in enumerate([(50, None), (50, None), (30, 1)])
        ]  # fmt: skip
        session.add_all(rewards)
        users: list[User] = []
        for _ in range(customers):
            user = await add_customer(session)
            for n in range(5):
                await ledger_visit(
                    session, user, venue, 10, at=ago(seconds=30) if n == 0 else ago(days=n)
                )
            users.append(user)
        await session.commit()
    return {"venue": venue, "member": member, "rewards": rewards, "users": users}


async def claim(sessions, redis, user: User, reward: Reward):
    async with sessions() as session:
        try:
            result, _ = await RedemptionService(session, redis).claim(
                user, reward.reward_code, Actor(ActorType.USER, user.id)
            )
        except AppException as error:
            await session.rollback()
            return error
        await session.commit()
        return result


async def rows(sessions, *where) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(Redemption).where(*where))


async def test_many_taps_make_one_code(sessions, redis) -> None:
    place = await setup(sessions)
    user, reward = place["users"][0], place["rewards"][0]

    results = await asyncio.gather(*(claim(sessions, redis, user, reward) for _ in range(5)))

    assert len({result.code for result in results}) == 1
    assert await rows(sessions, Redemption.user_id == user.id) == 1


async def test_two_rewards_at_once_cannot_overspend(sessions, redis) -> None:
    place = await setup(sessions)
    user = place["users"][0]  # 50 points: enough for one of the two

    results = await asyncio.gather(
        *(claim(sessions, redis, user, reward) for reward in place["rewards"][:2])
    )

    refused = [r for r in results if isinstance(r, AppException)]
    assert len(refused) == 1 and isinstance(refused[0], CodeWaitingException)
    assert await rows(sessions, Redemption.user_id == user.id) == 1


async def test_daily_limit_holds_under_a_rush(sessions, redis) -> None:
    place = await setup(sessions, customers=4)
    limited = place["rewards"][2]

    results = await asyncio.gather(
        *(claim(sessions, redis, user, limited) for user in place["users"])
    )

    assert sum(1 for r in results if isinstance(r, DailyLimitReachedException)) == 3
    assert await rows(sessions, Redemption.reward_id == limited.id) == 1


async def test_customers_claiming_together_get_different_codes(
    sessions, redis, monkeypatch
) -> None:
    place = await setup(sessions, customers=2)
    # Everyone draws 4242 first: one gets it, the other is refused by the database and draws on.
    draws = count()
    monkeypatch.setattr(redemptions, "new_code", lambda: "4242" if next(draws) < 2 else "1717")

    results = await asyncio.gather(
        *(
            claim(sessions, redis, user, reward)
            for user, reward in zip(place["users"], place["rewards"][:2], strict=True)
        )
    )

    assert sorted(result.code for result in results) == ["1717", "4242"]


async def test_give_and_reject_at_once_one_wins(sessions, redis) -> None:
    place = await setup(sessions)
    claimed = await claim(sessions, redis, place["users"][0], place["rewards"][0])
    member = place["member"]
    who = Actor(ActorType.VENUE_MEMBER, member.id)

    async def decide(give: bool):
        async with sessions() as session:
            service = RedemptionService(session, redis)
            try:
                if give:
                    result = await service.give(member, claimed.redemption_code, who)
                else:
                    result = await service.reject(
                        member, claimed.redemption_code, RedemptionRejectReason.STOCK, who
                    )
            except AppException as error:
                await session.rollback()
                return error
            await session.commit()
            return result

    results = await asyncio.gather(decide(True), decide(False))

    refused = [r for r in results if isinstance(r, AppException)]
    assert len(refused) == 1 and isinstance(refused[0], CodeClosedException)
    async with sessions() as session:
        decisions = await session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.entity_id == claimed.redemption_code,
                AuditLog.action.in_(("redemption.given", "redemption.rejected")),
            )
        )
    assert decisions == 1
