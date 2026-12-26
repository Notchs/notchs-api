"""The Notchs team's admin panel: real totals, venues, Notchs and customers.

Changing a venue's status or a customer's status needs the `admin` role; reviewers can look at
everything and remove fraudulent Notchs. Every change is in the audit log (`who`, the admin).
"""

from datetime import UTC, datetime, time, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.google_maps import GoogleMapsClient
from app.common.dependencies import PaginationParams
from app.common.schemas import PaginatedResponse
from app.common.time import IST, ist_date
from app.core.logging import get_logger
from app.modules.admin_panel.exceptions import (
    AdminCounterNotPairedException,
    AdminCustomerNotFoundException,
    AdminDeleteNotConfirmedException,
    AdminMapsLinkUnreadableException,
    AdminNotchNotFoundException,
    AdminStatusChangeNotAllowedException,
    AdminVenueAreaInvalidException,
    AdminVenueNotFoundException,
)
from app.modules.admin_panel.repository import AdminPanelRepository
from app.modules.admin_panel.schemas import (
    AdminCounterOut,
    AdminCustomerRow,
    AdminNotchRow,
    AdminScanRecord,
    AdminScansOut,
    AdminVenueDetailOut,
    AdminVenueLoginOut,
    AdminVenueRow,
    CustomerStatusTarget,
    OverviewOut,
    VenueLocationIn,
    VenueLocationOut,
    VenueStatusTarget,
)
from app.modules.audit.service import Actor, record
from app.modules.leaderboards.service import LeaderboardService
from app.modules.locations.models import Area
from app.modules.referrals.service import cancel_for_removed_visit
from app.modules.rewards.redemptions import cancel_waiting_codes
from app.modules.scans.models import ScanStatus, Visit, VisitStatus
from app.modules.tags.repository import TagRepository
from app.modules.users.deletion import delete_customer
from app.modules.users.models import User, UserStatus
from app.modules.venue_insights.repository import InsightsRepository
from app.modules.venue_insights.schemas import Range
from app.modules.venue_insights.service import MAX_SCANS, scan_totals, scans_since
from app.modules.venues.counters import ONLINE_WITHIN
from app.modules.venues.models import CounterDevice, Venue, VenueMember, VenueStatus
from app.modules.venues.profile import VenueProfileService
from app.modules.venues.schemas import VenueProfileUpdate

logger = get_logger(__name__)

NO_REASON_GIVEN = "No reason given"

# Which statuses an admin may move a venue to, from each status. A closed venue stays closed;
# going live needs a paired counter phone (pairing normally does it).
ALLOWED_VENUE_CHANGES: dict[str, set[VenueStatusTarget]] = {
    VenueStatus.PENDING: {VenueStatusTarget.CLOSED},
    VenueStatus.SIGNED: {VenueStatusTarget.PAUSED, VenueStatusTarget.CLOSED},
    VenueStatus.COUNTER_LIVE: {VenueStatusTarget.PAUSED, VenueStatusTarget.CLOSED},
    VenueStatus.PAUSED: {VenueStatusTarget.LIVE, VenueStatusTarget.CLOSED},
    VenueStatus.CLOSED: set(),
}


class AdminPanelService:
    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self.redis = redis
        self.repository = AdminPanelRepository(session)
        self.session = session

    async def overview(self, now: datetime | None = None) -> OverviewOut:
        now = now or datetime.now(UTC)
        today = ist_date(now)
        week_ago = today - timedelta(days=6)
        counts = await self.repository.overview_counts(
            today,
            week_ago,
            datetime.combine(today, time(), IST),
            datetime.combine(week_ago, time(), IST),
        )
        return OverviewOut(calculated_at=now, **counts)

    async def venues(
        self, pagination: PaginationParams, *, status: str | None, q: str | None
    ) -> PaginatedResponse[AdminVenueRow]:
        now = datetime.now(UTC)
        rows, total = await self.repository.venues(
            status=status,
            q=q,
            week_ago=ist_date(now) - timedelta(days=6),
            offset=pagination.offset,
            limit=pagination.size,
        )
        items = [
            AdminVenueRow(
                venue_code=row.Venue.venue_code,
                name=row.Venue.name,
                category=row.Venue.category,
                area=row.area,
                status=row.Venue.status,
                joined_at=row.Venue.created_at,
                counter_paired=bool(row.paired),
                counter_online=bool(row.paired)
                and row.last_seen_at is not None
                and now - row.last_seen_at <= ONLINE_WITHIN,
                counter_last_seen_at=row.last_seen_at,
                total_notchs=row.total_notchs,
                notchs_last_7_days=row.notchs_last_7_days,
                scans_last_7_days=row.scans_last_7_days,
                refused_scans_last_7_days=row.refused_scans_last_7_days,
                latitude=row.Venue.latitude,
                longitude=row.Venue.longitude,
            )
            for row in rows
        ]
        return PaginatedResponse.build(items, total, pagination.page, pagination.size)

    async def venue_detail(self, venue_code: str) -> AdminVenueDetailOut:
        now = datetime.now(UTC)
        row = await self.repository.venue_row(
            venue_code, week_ago=ist_date(now) - timedelta(days=6)
        )
        if row is None:
            raise AdminVenueNotFoundException()
        venue: Venue = row.Venue
        counter = await self.repository.counter_of(venue.id)
        tags = TagRepository(self.session)
        return AdminVenueDetailOut(
            profile=await VenueProfileService(self.session).profile_of(venue.id),
            status_reason=venue.status_reason,
            joined_at=venue.created_at,
            signed_at=venue.signed_at,
            live_at=venue.live_at,
            closed_at=venue.closed_at,
            latitude=venue.latitude,
            longitude=venue.longitude,
            founding_number=venue.founding_venue_no,
            free_until=venue.free_until,
            rewards_enabled=venue.rewards_enabled,
            rewards_requested_at=venue.rewards_requested_at,
            total_notchs=row.total_notchs,
            notchs_last_7_days=row.notchs_last_7_days,
            tags=[tag.name for tag in await tags.venue_tags(venue.id)],
            menu_items=[tag.name for tag in await tags.venue_items(venue.id)],
            application_code=await self.repository.application_code_of(venue.id),
            counter=_counter_out(counter, now) if counter else None,
            logins=[_login_out(m) for m in await self.repository.logins_of(venue.id)],
        )

    async def venue_scans(
        self, venue_code: str, range_: Range, now: datetime | None = None
    ) -> AdminScansOut:
        """The venue's scan attempts with the same totals it sees itself (venue_insights),
        but customers by @handle instead of a guest number."""
        venue = await self.repository.venue_by_code(venue_code)
        if venue is None:
            raise AdminVenueNotFoundException()
        rows = await InsightsRepository(self.session).scans(
            venue.id, scans_since(range_, now), with_handle=True
        )
        return AdminScansOut(
            venue_code=venue.venue_code,
            range=range_,
            scan_totals=scan_totals(rows),
            scans=[
                AdminScanRecord(
                    received_at=row.created_at,
                    scan_result=(
                        ScanStatus.VERIFIED
                        if row.status == ScanStatus.VERIFIED
                        else row.reject_reason
                    ),
                    notch_number=row.notch_no,
                    customer_handle=row.handle,
                    code=row.code_submitted,
                    counter_name=row.counter_name,
                )
                for row in rows[:MAX_SCANS]
            ],
        )

    async def update_venue(
        self, who: Actor, venue_code: str, body: VenueProfileUpdate
    ) -> AdminVenueDetailOut:
        """The fields the venue itself can edit, with the same rules (venues/profile.py). Never
        its kind of place (team decision, 25 Dec 2026). Audited as `venue.profile_updated`, by
        the admin."""
        venue = await self.repository.venue_by_code(venue_code)
        if venue is None:
            raise AdminVenueNotFoundException()
        await VenueProfileService(self.session).update_venue(venue.id, body, who=who)
        return await self.venue_detail(venue_code)

    async def set_venue_status(
        self,
        who: Actor,
        venue_code: str,
        target: VenueStatusTarget,
        *,
        reason: str | None = None,
    ) -> Venue:
        venue = await self.repository.venue_by_code(venue_code, for_update=True)
        if venue is None:
            raise AdminVenueNotFoundException()
        if venue.status == target:
            return venue  # a double click: already done
        if target not in ALLOWED_VENUE_CHANGES.get(venue.status, set()):
            raise AdminStatusChangeNotAllowedException()
        if (
            target is VenueStatusTarget.LIVE
            and await self.repository.paired_counter(venue.id) is None
        ):
            raise AdminCounterNotPairedException()
        before = venue.status
        now = datetime.now(UTC)
        venue.status = target
        # When it went live, closed or reopened, and why it is paused or closed.
        if target == VenueStatus.COUNTER_LIVE and venue.live_at is None:
            venue.live_at = now
        if target == VenueStatus.CLOSED:
            venue.closed_at = now
        paused_or_closed = target in (VenueStatus.PAUSED, VenueStatus.CLOSED)
        before_reason = venue.status_reason
        venue.status_reason = reason if paused_or_closed else None
        await self.session.flush()
        await record(
            self.session,
            who,
            "venue.status_changed",
            "venues",
            venue.venue_code,
            before={"status": before, "status_reason": before_reason},
            after={"status": target, "status_reason": venue.status_reason},
        )
        logger.info(
            "Admin %s changed venue %s from %s to %s", who.id, venue.venue_code, before, target
        )
        return venue

    async def set_venue_location(
        self, who: Actor, venue_code: str, body: VenueLocationIn, maps: GoogleMapsClient
    ) -> VenueLocationOut:
        latitude, longitude = body.latitude, body.longitude
        if body.google_maps_url is not None:
            # Before the venue's row is locked, so nothing waits on Google.
            pin = await maps.find_pin(body.google_maps_url)
            if pin is None:
                raise AdminMapsLinkUnreadableException()
            latitude, longitude = pin
        venue = await self.repository.venue_by_code(venue_code, for_update=True)
        if venue is None:
            raise AdminVenueNotFoundException()
        area_id = body.area_id or venue.area_id
        area = await self.session.get(Area, area_id) if area_id else None
        if body.area_id is not None and (area is None or area.city_id != venue.city_id):
            raise AdminVenueAreaInvalidException()
        old_area = await self.session.get(Area, venue.area_id) if venue.area_id else None
        before = _location(venue, old_area)
        venue.area_id = area_id
        if latitude is not None:
            venue.latitude, venue.longitude = latitude, longitude
        await self.session.flush()
        after = _location(venue, area)
        changed = [key for key in after if after[key] != before[key]]
        if changed:
            await record(
                self.session,
                who,
                "venue.location_changed",
                "venues",
                venue.venue_code,
                before={key: before[key] for key in changed},
                after={key: after[key] for key in changed},
            )
        logger.info("Admin %s set the location of venue %s", who.id, venue.venue_code)
        return VenueLocationOut(
            venue_code=venue.venue_code,
            latitude=venue.latitude,
            longitude=venue.longitude,
            area=area.name if area else None,
        )

    async def notchs(
        self, pagination: PaginationParams, *, venue_code: str | None, status: str | None
    ) -> PaginatedResponse[AdminNotchRow]:
        rows, total = await self.repository.notchs(
            venue_code=venue_code,
            status=status,
            offset=pagination.offset,
            limit=pagination.size,
        )
        items = [
            _notch_row(row.Visit, row.venue_code, row.venue_name, row.handle, row.points)
            for row in rows
        ]
        return PaginatedResponse.build(items, total, pagination.page, pagination.size)

    async def revoke(
        self, who: Actor, venue_code: str, notch_no: int, reason: str
    ) -> AdminNotchRow:
        """Remove a fraudulent Notch: it stops counting for ranks, rewards and the venue's
        numbers. Doing it twice changes nothing."""
        venue = await self.repository.venue_by_code(venue_code)
        if venue is None:
            raise AdminNotchNotFoundException()
        visit = await self.repository.notch(venue.id, notch_no)
        if visit is None:
            raise AdminNotchNotFoundException()
        points = await self.repository.visit_points(visit.id)
        if visit.status != VisitStatus.REVOKED:
            before = visit.status
            visit.status = VisitStatus.REVOKED
            visit.revoked_at = datetime.now(UTC)
            visit.revoked_reason = reason
            visit.revoked_by_admin_id = who.id
            await self.session.flush()
            await record(
                self.session,
                who,
                "visit.revoked",
                "visits",
                f"{venue.venue_code}/{notch_no}",
                before={"status": before},
                after={"status": VisitStatus.REVOKED, "revoked_reason": reason},
            )
            # The reason is admin-written text: stored and audited, not logged.
            logger.info("Admin %s removed Notch %s at venue %s", who.id, notch_no, venue.venue_code)
            await cancel_for_removed_visit(self.session, visit.id)
            # Its 10 points at the place stop counting: codes waiting there are cancelled.
            if visit.user_id is not None:
                await cancel_waiting_codes(self.session, visit.user_id, venue_id=visit.venue_id)
            # Ranks are rebuilt from the database every hour; take the points off now too.
            if visit.user_id is not None:
                try:
                    await self.session.flush()  # the board is read back from the database
                    await LeaderboardService(self.redis).sync_user(self.session, visit.user_id)
                except RedisError:
                    logger.exception("Notch %s removed; ranks fix at the next rebuild", notch_no)
        user = await self.session.get(User, visit.user_id) if visit.user_id else None
        handle = user.handle if user else None
        return _notch_row(visit, venue.venue_code, venue.name, handle, points)

    async def customers(
        self, pagination: PaginationParams, *, status: str | None, q: str | None
    ) -> PaginatedResponse[AdminCustomerRow]:
        rows, total = await self.repository.customers(
            status=status, q=q, offset=pagination.offset, limit=pagination.size
        )
        items = [
            AdminCustomerRow(
                handle=row.User.handle,
                name=row.User.name,
                phone_last_4_digits=f"…{row.User.phone_e164[-4:]}",
                city=row.city,
                status=row.User.status,
                founding_member_number=row.User.founding_member_no,
                total_notchs=row.total_notchs,
                joined_at=row.User.created_at,
                last_seen_at=row.User.last_seen_at,
            )
            for row in rows
        ]
        return PaginatedResponse.build(items, total, pagination.page, pagination.size)

    async def set_customer_status(
        self,
        who: Actor,
        handle: str,
        target: CustomerStatusTarget,
        *,
        reason: str | None = None,
    ) -> None:
        user = await self.repository.customer_by_handle(handle)
        if user is None or user.status == UserStatus.DELETED:
            raise AdminCustomerNotFoundException()
        if user.status == target:
            return
        before = user.status
        user.status = target
        if target == UserStatus.BLOCKED:
            # Every block says when and why (the panel may not ask for a reason yet).
            user.blocked_at = datetime.now(UTC)
            user.blocked_reason = reason or NO_REASON_GIVEN
        else:
            user.blocked_at = user.blocked_reason = None
        await self.session.flush()
        await record(
            self.session,
            who,
            "customer.status_changed",
            "users",
            str(user.id),
            before={"status": before},
            after={"status": target, "blocked_reason": user.blocked_reason},
        )
        logger.info("Admin %s set customer %s to %s", who.id, user.id, target)

    async def delete_customer(self, who: Actor, handle: str, confirm: str) -> None:
        """When a customer asks support to delete their account (users/deletion.py)."""
        if confirm.strip().lower().lstrip("@") != handle:
            raise AdminDeleteNotConfirmedException()
        user = await self.repository.customer_by_handle(handle)
        if user is None or user.status == UserStatus.DELETED:
            raise AdminCustomerNotFoundException()
        # Audited inside, with the deletion (the account's id only).
        await delete_customer(self.session, self.redis, user.id, who=who)
        logger.info("Admin %s deleted customer %s on request", who.id, user.id)


def _counter_out(counter: CounterDevice, now: datetime) -> AdminCounterOut:
    paired = counter.token_hash is not None
    return AdminCounterOut(
        label=counter.label,
        status=counter.status,
        paired=paired,
        online=paired
        and counter.last_seen_at is not None
        and now - counter.last_seen_at <= ONLINE_WITHIN,
        paired_at=counter.paired_at,
        last_seen_at=counter.last_seen_at,
        device_model=counter.device_model,
        app_version=counter.app_version,
    )


def _login_out(member: VenueMember) -> AdminVenueLoginOut:
    """The phone number by its last 4 digits only (team decision, 25 Dec 2026)."""
    return AdminVenueLoginOut(
        name=member.name,
        email=member.email,
        phone_last_4=member.phone_e164[-4:],
        role=member.role,
        status=member.status,
        password_set=member.password_hash is not None,
        last_login_at=member.last_login_at,
        created_at=member.created_at,
    )


def _location(venue: Venue, area: Area | None) -> dict[str, object]:
    """For the audit entry: the pin, and the area by name (not its id)."""
    return {
        "latitude": venue.latitude,
        "longitude": venue.longitude,
        "area": area.name if area else None,
    }


def _notch_row(
    visit: Visit, venue_code: str, venue_name: str, handle: str | None, points: int
) -> AdminNotchRow:
    return AdminNotchRow(
        venue_code=venue_code,
        venue_name=venue_name,
        notch_number=visit.notch_no,
        customer_handle=handle,
        visit_date=visit.visit_date,
        visited_at=visit.visited_at,
        visit_number_here=visit.visit_no_at_venue,
        status=visit.status,
        points=points,
    )
