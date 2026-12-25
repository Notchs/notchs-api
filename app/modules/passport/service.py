"""The customer's passport on the website: who they are, their Notchs and the monthly reward."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Row, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.storage import PhotoStorage, StorageError
from app.common.schemas import PaginatedResponse
from app.common.time import ist_date
from app.core import rate_limit
from app.core.logging import get_logger
from app.modules.audit.service import Actor, record
from app.modules.consents.models import Consent, ConsentChannel, ConsentPurpose
from app.modules.consents.service import record_user_consent
from app.modules.leaderboards.service import LeaderboardService, Period
from app.modules.locations.models import Area, City
from app.modules.passport import home, rewards
from app.modules.passport.exceptions import (
    PassportAreaInvalidException,
    PassportBirthDateInvalidException,
    PhotoInvalidException,
    PhotoRateLimitedException,
    PhotoStorageFailedException,
    PhotoStorageNotConfiguredException,
)
from app.modules.passport.repository import PassportRepository
from app.modules.passport.schemas import (
    AgeOut,
    AreaNotchsOut,
    CategoryPlacesOut,
    CityNotchsOut,
    HomeOut,
    HomePlaceOut,
    HomeRankOut,
    MeOut,
    MeUpdate,
    NextStepOut,
    NotchOut,
    PlaceRef,
    RewardOut,
    Totals,
    VisitedPlaceOut,
)
from app.modules.scans.niches import niche_of
from app.modules.users.age import MIN_AGE, age_on, age_range
from app.modules.users.consent import BIRTHDAY_CONSENT_TEXT, BIRTHDAY_CONSENT_VERSION
from app.modules.users.models import User
from app.modules.users.photos import CONTENT_TYPE, PhotoInvalidError, clean_photo, photo_key
from app.modules.venues.repository import VenueRepository

logger = get_logger(__name__)

MAX_PHOTOS_PER_HOUR = 10
OLDEST_BIRTH_DATE = date(1900, 1, 1)

# What `PATCH /me` can change, and the names the audit log gives them.
PROFILE_FIELDS = (
    "name",
    "area_id",
    "theme",
    "instagram_handle",
    "show_instagram_to_venues",
    "birth_date",
)
AUDIT_NAMES = {"area_id": "area", "instagram_handle": "instagram"}


def _home_place(row: Row[Any]) -> dict[str, Any]:
    return {
        "venue_code": row.venue_code,
        "name": row.name,
        "area": row.area,
        "category": row.category,
        "colour": niche_of(row.category).colour,
    }


def _month_bounds(day: date) -> tuple[date, date]:
    start = day.replace(day=1)
    end = (
        start.replace(year=start.year + 1, month=1)
        if start.month == 12
        else start.replace(month=start.month + 1)
    )
    return start, end


class PassportService:
    def __init__(
        self,
        session: AsyncSession,
        storage: PhotoStorage | None = None,
        redis: Redis | None = None,
    ) -> None:
        self.session = session
        self.repository = PassportRepository(session)
        self.storage = storage
        self.redis = redis

    async def me(self, user: User, now: datetime | None = None) -> MeOut:
        today = ist_date(now or datetime.now(UTC))
        city = await self.session.get(City, user.city_id) if user.city_id else None
        area = await self.session.get(Area, user.area_id) if user.area_id else None
        total_notchs, places, points = await self.repository.totals(user.id)
        return MeOut(
            name=user.name,
            handle=user.handle,
            phone=user.phone_e164,
            photo_url=await self._photo_url(user),
            city=PlaceRef(id=city.id, name=city.name) if city else None,
            area=PlaceRef(id=area.id, name=area.name) if area else None,
            is_public=user.is_public,
            theme=user.theme,
            founding_member_number=user.founding_member_no,
            instagram_handle=user.instagram_handle,
            show_instagram_to_venues=user.show_instagram_to_venues,
            member_since=user.created_at,
            age=AgeOut(
                birth_date=user.birth_date,
                age_range=age_range(user.birth_date, today),
                confirmed_18_plus_at=user.age_confirmed_at,
                consent_text=BIRTHDAY_CONSENT_TEXT,
                consent_version=BIRTHDAY_CONSENT_VERSION,
            ),
            totals=Totals(total_notchs=total_notchs, places=places, points=points),
        )

    async def update_me(self, user: User, body: MeUpdate, *, who: Actor) -> MeOut:
        """Saves the fields sent. The audit entry names the changed fields only: a customer's
        name, Instagram, area and date of birth are personal, so their values stay out."""
        changes = body.model_dump(exclude_unset=True)
        old = {field: getattr(user, field) for field in PROFILE_FIELDS}
        if "area_id" in changes:
            area_id = changes.pop("area_id")
            if area_id is None:
                user.area_id = None
            else:
                # Only an area of the customer's city (any city before their first scan).
                area = await self.repository.area_in_city(area_id, user.city_id)
                if area is None:
                    raise PassportAreaInvalidException()
                user.area_id = area.id
                user.city_id = area.city_id
        for field in ("name", "theme", "show_instagram_to_venues"):
            if changes.get(field) is not None:
                setattr(user, field, changes[field])
        if "instagram_handle" in changes:
            user.instagram_handle = changes["instagram_handle"]
            if user.instagram_handle is None:
                user.show_instagram_to_venues = False
        if "birth_date" in changes:
            await self._set_birth_date(user, changes["birth_date"])
        await self.session.flush()
        changed = [field for field in PROFILE_FIELDS if getattr(user, field) != old[field]]
        if changed:
            after: dict[str, Any] = {"changed": [AUDIT_NAMES.get(f, f) for f in changed]}
            if "show_instagram_to_venues" in changed:  # a privacy choice: its value is kept
                after["show_instagram_to_venues"] = user.show_instagram_to_venues
            await record(
                self.session, who, "customer.profile_updated", "users", str(user.id), after=after
            )
        return await self.me(user)

    async def _set_birth_date(self, user: User, birth_date: date | None) -> None:
        """Saving it for the first time records the consent with its exact words; removing it
        withdraws that consent. Changing an existing date keeps the consent already given."""
        now = datetime.now(UTC)
        if birth_date is None:
            if user.birth_date is not None:
                await self.session.execute(
                    update(Consent)
                    .where(
                        Consent.user_id == user.id,
                        Consent.purpose == ConsentPurpose.BIRTHDAY,
                        Consent.withdrawn_at.is_(None),
                    )
                    .values(withdrawn_at=now)
                )
            user.birth_date = None
            return
        today = ist_date(now)
        if birth_date < OLDEST_BIRTH_DATE or age_on(birth_date, today) < MIN_AGE:
            raise PassportBirthDateInvalidException()
        if user.birth_date is None:
            await record_user_consent(
                self.session,
                user.id,
                purpose=ConsentPurpose.BIRTHDAY,
                version=BIRTHDAY_CONSENT_VERSION,
                wording=BIRTHDAY_CONSENT_TEXT,
                channel=ConsentChannel.WEBSITE,
                accepted_at=now,
            )
        user.birth_date = birth_date

    async def places(self, user: User) -> list[CategoryPlacesOut]:
        """Places visited, by kind; the kind with the most visits first."""
        groups: dict[str, CategoryPlacesOut] = {}
        for row in await self.repository.visited_places(user.id):
            group = groups.get(row.niche)
            if group is None:
                niche = niche_of(row.niche)
                group = groups[row.niche] = CategoryPlacesOut(
                    category=row.niche,
                    category_name=niche.label,
                    colour=niche.colour,
                    places=0,
                    visits=0,
                    venues=[],
                )
            group.places += 1
            group.visits += row.visits
            group.venues.append(
                VisitedPlaceOut(
                    venue_code=row.venue_code,
                    venue_name=row.venue_name,
                    area=row.area,
                    city=row.city,
                    visits=row.visits,
                    first_visit=row.first_visit,
                    last_visit=row.last_visit,
                )
            )
        return sorted(groups.values(), key=lambda g: (-g.visits, -g.places, g.category_name))

    async def notchs_by_location(self, user: User) -> list[CityNotchsOut]:
        """Notchs per city and area, the busiest first."""
        cities: dict[object, CityNotchsOut] = {}
        for row in await self.repository.notchs_by_area(user.id):
            city = cities.get(row.city_id)
            if city is None:
                city = cities[row.city_id] = CityNotchsOut(
                    city=PlaceRef(id=row.city_id, name=row.city_name),
                    total_notchs=0,
                    places=0,
                    areas=[],
                )
            city.total_notchs += row.total_notchs
            city.areas.append(
                AreaNotchsOut(
                    area=PlaceRef(id=row.area_id, name=row.area_name) if row.area_id else None,
                    total_notchs=row.total_notchs,
                    places=row.places,
                )
            )
        places = await self.repository.places_per_city(user.id)
        for city_id, city in cities.items():
            city.places = places.get(city_id, 0)
            city.areas.sort(key=lambda a: (-a.total_notchs, a.area is None, a.area and a.area.name))
        return sorted(cities.values(), key=lambda c: (-c.total_notchs, c.city.name))

    # --- profile picture --------------------------------------------------------------------

    async def set_photo(self, user: User, data: bytes, *, who: Actor) -> MeOut:
        storage = self._configured_storage()
        assert self.redis is not None
        if not await rate_limit.hit(
            self.redis, f"rl:photo:{user.id}", limit=MAX_PHOTOS_PER_HOUR, window_seconds=3600
        ):
            raise PhotoRateLimitedException()
        try:
            cleaned = clean_photo(data)
        except PhotoInvalidError as exc:
            raise PhotoInvalidException() from exc
        key = photo_key(user.id)
        try:
            await storage.put(key, cleaned, CONTENT_TYPE)
        except StorageError as exc:
            raise PhotoStorageFailedException() from exc
        old = user.photo_s3_key
        user.photo_s3_key = key
        await self.session.flush()
        await self._photo_changed(who, user, "set")
        if old:
            await self._delete_quietly(old)
        logger.info("Customer %s changed their photo", user.id)
        return await self.me(user)

    async def remove_photo(self, user: User, *, who: Actor) -> MeOut:
        old = user.photo_s3_key
        user.photo_s3_key = None
        await self.session.flush()
        if old:
            await self._photo_changed(who, user, "removed")
        if old and self.storage is not None and self.storage.configured:
            await self._delete_quietly(old)
        return await self.me(user)

    async def _photo_changed(self, who: Actor, user: User, photo: str) -> None:
        """Only that it changed: the picture and its storage key stay out of the log."""
        await record(
            self.session,
            who,
            "customer.photo_changed",
            "users",
            str(user.id),
            after={"photo": photo},
        )

    def _configured_storage(self) -> PhotoStorage:
        if self.storage is None or not self.storage.configured:
            raise PhotoStorageNotConfiguredException()
        return self.storage

    async def _photo_url(self, user: User) -> str | None:
        if not user.photo_s3_key or self.storage is None or not self.storage.configured:
            return None
        try:
            return await self.storage.signed_url(user.photo_s3_key)
        except Exception:  # a broken link must never break the whole profile
            logger.exception("Could not sign the photo link for customer %s", user.id)
            return None

    async def _delete_quietly(self, key: str) -> None:
        """The profile already points away from it; a leftover file is only logged."""
        assert self.storage is not None
        try:
            await self.storage.delete(key)
        except StorageError:
            logger.warning("Old photo %s was not deleted from storage", key)

    async def notches(self, user: User, page: int, size: int) -> PaginatedResponse[NotchOut]:
        rows, total = await self.repository.notches(user.id, offset=(page - 1) * size, limit=size)
        items = []
        for row in rows:
            niche = niche_of(row.category)
            items.append(
                NotchOut(
                    notch_number=row.notch_no,
                    venue_name=row.venue_name,
                    venue_area=row.venue_area,
                    category=row.category,
                    colour=niche.colour,
                    visit_date=row.visit_date,
                    visited_at=row.visited_at,
                    visit_number_here=row.visit_no_at_venue,
                    points=row.points,
                )
            )
        return PaginatedResponse.build(items, total, page, size)

    async def reward(self, user: User, now: datetime | None = None) -> RewardOut:
        today = ist_date(now or datetime.now(UTC))
        start, end = _month_bounds(today)
        new_cafes = await self.repository.first_visits_between(
            user.id, rewards.REWARD_CATEGORY, start, end
        )
        return RewardOut(
            month=start.strftime("%Y-%m"),
            new_cafes=new_cafes,
            new_cafes_needed=rewards.NEW_CAFES_NEEDED,
            qualifies_for_reward=new_cafes >= rewards.NEW_CAFES_NEEDED,
            reward_amount_rupees=rewards.REWARD_VALUE_RUPEES,
        )

    async def home(self, user: User, now: datetime | None = None) -> HomeOut:
        """The home page in one call (passport/home.py has the rules)."""
        now = now or datetime.now(UTC)
        today = ist_date(now)
        start, end = _month_bounds(today)
        closest = await self.repository.closest_to_regular(user.id, home.REGULAR_FROM)
        return HomeOut(
            month=start.strftime("%Y-%m"),
            notchs_this_month=await self.repository.notches_between(user.id, start, end),
            rank=await self._home_rank(user, now),
            next_step=(
                NextStepOut(
                    **_home_place(closest), visits=closest.visits, regular_at=home.REGULAR_FROM
                )
                if closest is not None
                else None
            ),
            unnotched=await self._unnotched(user, today),
        )

    async def _home_rank(self, user: User, now: datetime) -> HomeRankOut | None:
        """This month's rank in their home city. Redis being down only hides the rank: the
        rest of the home page still loads."""
        if user.city_id is None or self.redis is None:
            return None
        try:
            rank = await LeaderboardService(self.redis).rank_of(
                user.city_id, user.id, Period.MONTH, now=now
            )
        except RedisError:
            logger.warning("Leaderboard unavailable; home page for %s shows no rank", user.id)
            return None
        if rank is None:
            return None
        city = await self.session.get(City, user.city_id)
        if city is None:
            return None
        return HomeRankOut(rank=rank.rank, city=PlaceRef(id=city.id, name=city.name))

    async def _unnotched(self, user: User, today: date) -> HomePlaceOut | None:
        if user.city_id is None:
            return None
        tied = await self.repository.trending_not_visited(
            user.id,
            user.city_id,
            since=today - timedelta(days=home.TRENDING_DAYS - 1),
            until=today,
            min_customers=home.TRENDING_MIN_CUSTOMERS,
            limit=home.TRENDING_CANDIDATES,
        )
        if not tied:
            return None
        # Equal on customers: the one higher on the map wins (names keep it stable after that).
        scores = await VenueRepository(self.session).visit_scores([row.id for row in tied], today)
        best = min(
            tied,
            key=lambda row: (
                -(scores[row.id].points if row.id in scores else 0),
                -(scores[row.id].customers if row.id in scores else 0),
                row.name,
                str(row.id),
            ),
        )
        return HomePlaceOut(**_home_place(best))
