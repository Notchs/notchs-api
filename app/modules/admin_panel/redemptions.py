"""Reward claims for the Notchs team: view only (team decision, 26 Dec 2026).

    list            every venue's claims, newest first, with totals; filters: venue, result,
                    India-time dates (default the last 30 days, at most a year) and @handle
    venue summary   one venue's last 30 days, with warning signs

Admins never give, refuse or cancel a claim: codes run out on their own after 10 minutes, and
the venue refuses at the counter. Customers appear by @handle, never their number, and the
4-digit code is never shown. Every number comes from real claims.

Warning signs (simple counts over the venue's last 30 days):
    shared_codes   at least 3 refusals for "a different person", and at least 1 in 5 of the
                   claims the venue decided: customers may be sharing codes
    many_expired   at least 5 codes ran out, and at least 3 in 10 claims: staff may not be
                   checking codes, or customers find the claim confusing
"""

import math
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.dependencies import PaginationParams
from app.common.time import IST, ist_date
from app.modules.admin_panel.exceptions import (
    AdminRangeInvalidException,
    AdminVenueNotFoundException,
)
from app.modules.admin_panel.repository import AdminPanelRepository
from app.modules.admin_panel.schemas import (
    AdminRedemptionRow,
    AdminRedemptionsOut,
    AdminVenueRedemptionsOut,
    RedemptionTotals,
    RedemptionWarning,
)
from app.modules.rewards.models import RedemptionRejectReason, RedemptionStatus

DEFAULT_DAYS = 30
MAX_DAYS = 366

SHARED_CODES_MIN = 3
SHARED_CODES_SHARE = 0.2
MANY_EXPIRED_MIN = 5
MANY_EXPIRED_SHARE = 0.3


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), IST)


def _range(since: date | None, until: date | None, now: datetime) -> tuple[date, date]:
    until = until or ist_date(now)
    since = since or until - timedelta(days=DEFAULT_DAYS - 1)
    if since > until or (until - since).days >= MAX_DAYS:
        raise AdminRangeInvalidException()
    return since, until


def totals_of(rows: Sequence[Row[Any]]) -> RedemptionTotals:
    by_result: dict[str, int] = {}
    reasons: dict[str, int] = {}
    points_given = cost = without_cost = 0
    for row in rows:
        by_result[row.result] = by_result.get(row.result, 0) + row.claims
        if row.result == RedemptionStatus.REJECTED and row.reject_reason:
            reasons[row.reject_reason] = reasons.get(row.reject_reason, 0) + row.claims
        if row.result == RedemptionStatus.GIVEN:
            points_given += row.points
            cost += row.cost
            without_cost += row.claims - row.with_cost
    return RedemptionTotals(
        claimed=sum(by_result.values()),
        waiting=by_result.get(RedemptionStatus.WAITING, 0),
        given=by_result.get(RedemptionStatus.GIVEN, 0),
        rejected=by_result.get(RedemptionStatus.REJECTED, 0),
        rejected_by_reason=reasons,
        expired=by_result.get(RedemptionStatus.EXPIRED, 0),
        cancelled=by_result.get(RedemptionStatus.CANCELLED, 0),
        points_given=points_given,
        cost_rupees_given=cost,
        given_without_cost=without_cost,
    )


def warnings_of(totals: RedemptionTotals) -> list[RedemptionWarning]:
    warnings = []
    decided = totals.given + totals.rejected
    person = totals.rejected_by_reason.get(RedemptionRejectReason.PERSON, 0)
    if person >= SHARED_CODES_MIN and person >= SHARED_CODES_SHARE * decided:
        warnings.append(
            RedemptionWarning(
                kind="shared_codes",
                count=person,
                message=(
                    f"{person} claims were refused for a different person: customers may be "
                    "sharing codes."
                ),
            )
        )
    if totals.expired >= MANY_EXPIRED_MIN and totals.expired >= MANY_EXPIRED_SHARE * totals.claimed:
        warnings.append(
            RedemptionWarning(
                kind="many_expired",
                count=totals.expired,
                message=(
                    f"{totals.expired} codes ran out unused: staff may not be checking codes, "
                    "or customers find claiming confusing."
                ),
            )
        )
    return warnings


class RedemptionsService:
    def __init__(self, session: AsyncSession) -> None:
        self.repository = AdminPanelRepository(session)

    async def list(
        self,
        pagination: PaginationParams,
        *,
        venue_code: str | None,
        status: str | None,
        handle: str | None,
        since: date | None,
        until: date | None,
        now: datetime | None = None,
    ) -> AdminRedemptionsOut:
        now = now or datetime.now(UTC)
        since, until = _range(since, until, now)
        window = {
            "now": now,
            "start": _midnight(since),
            "end": _midnight(until + timedelta(days=1)),
            "venue_code": venue_code,
            "handle": handle,
        }
        rows, total = await self.repository.claims(
            **window, status=status, offset=pagination.offset, limit=pagination.size
        )
        return AdminRedemptionsOut(
            items=[_row(row) for row in rows],
            total=total,
            page=pagination.page,
            size=pagination.size,
            pages=math.ceil(total / pagination.size),
            since=since,
            until=until,
            totals=totals_of(await self.repository.claim_counts(**window)),
        )

    async def venue_summary(
        self, venue_code: str, now: datetime | None = None
    ) -> AdminVenueRedemptionsOut:
        now = now or datetime.now(UTC)
        if await self.repository.venue_by_code(venue_code) is None:
            raise AdminVenueNotFoundException()
        since, until = _range(None, None, now)
        totals = totals_of(
            await self.repository.claim_counts(
                now=now,
                start=_midnight(since),
                end=_midnight(until + timedelta(days=1)),
                venue_code=venue_code,
            )
        )
        return AdminVenueRedemptionsOut(
            venue_code=venue_code,
            since=since,
            until=until,
            totals=totals,
            warnings=warnings_of(totals),
        )


def _row(row: Row[Any]) -> AdminRedemptionRow:
    claim = row.Redemption
    expired_now = row.result == RedemptionStatus.EXPIRED and claim.closed_at is None
    return AdminRedemptionRow(
        redemption_code=claim.redemption_code,
        claimed_at=claim.created_at,
        venue_code=row.venue_code,
        venue_name=row.venue_name,
        reward_code=row.reward_code,
        reward_name=row.reward_name,
        customer_handle=row.handle,
        points=claim.points,
        status=row.result,
        reject_reason=claim.reject_reason,
        closed_at=claim.expires_at if expired_now else claim.closed_at,
    )
