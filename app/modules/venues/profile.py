"""What a venue's owner sees and edits about their own place (team decision, 10 Nov 2026: owners
edit almost everything, but never the numbers). One login per place, so there is no team.

    editable     name, tagline, full description, address, landmark, area (in its city),
                 opening hours, menu and website links, Instagram, contact number, amenities,
                 and whether it shows on Discover
    read-only    kind of place, scan code, status, founding number, billing; and every count,
                 which only ever comes from real Notchs

Renaming keeps the venue's link (slug) and scan code, so printed QRs and shared links keep working.

The admin panel edits the same fields through `update_venue` (team decision, 25 Dec 2026). The
kind of place stays read-only for admins too: founding numbers and points depend on it.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.modules.audit.service import Actor, is_forbidden_key, record
from app.modules.locations.models import Area, City
from app.modules.scans.niches import niche_of
from app.modules.venues.amenities import AMENITIES
from app.modules.venues.exceptions import VenueLocationInvalidException, VenueNotFoundException
from app.modules.venues.founding import (
    FOUNDING_DISCOUNT_PERCENT,
    FREE_MONTHS,
    founding_spots,
    founding_taken,
)
from app.modules.venues.models import Venue, VenueMember
from app.modules.venues.schemas import (
    AreaOption,
    VenueBillingOut,
    VenueProfileOut,
    VenueProfileUpdate,
)

logger = get_logger(__name__)

# Fields with a different name from their `venues` column.
COLUMNS = {"tagline": "description", "full_description": "about"}


@dataclass(frozen=True, slots=True)
class _Place:
    venue: Venue
    city: str
    area: Area | None
    areas: list[Area]


class VenueProfileService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def profile(self, member: VenueMember) -> VenueProfileOut:
        return await self.profile_of(member.venue_id)

    async def profile_of(self, venue_id: uuid.UUID) -> VenueProfileOut:
        """The same view for the admin panel's venue page."""
        return self._out(await self._place(venue_id))

    async def update(
        self, member: VenueMember, body: VenueProfileUpdate, *, who: Actor
    ) -> VenueProfileOut:
        return await self.update_venue(member.venue_id, body, who=who)

    async def update_venue(
        self, venue_id: uuid.UUID, body: VenueProfileUpdate, *, who: Actor
    ) -> VenueProfileOut:
        """Saves the fields sent, by the owner or an admin (same fields, same rules; `who` says
        which). The audit entry lists every changed field, with the old and new values; the
        area by name, and the contact number's value never (only that it changed)."""
        place = await self._place(venue_id, lock=True)
        venue = place.venue
        data = body.model_dump(exclude_unset=True)
        new_area = None
        if "area_id" in data and data["area_id"] is not None:
            new_area = await self.session.get(Area, data["area_id"])
            if new_area is None or new_area.city_id != venue.city_id:
                raise VenueLocationInvalidException()
        before: dict[str, object] = {}
        after: dict[str, object] = {}
        for field, value in data.items():
            column = COLUMNS.get(field, field)
            old = getattr(venue, column)
            if old != value:
                before[column], after[column] = old, value
            setattr(venue, column, value)
        await self.session.flush()
        if after:
            if "area_id" in after:
                before["area"] = place.area.name if place.area else None
                after["area"] = new_area.name if new_area else None
                del before["area_id"], after["area_id"]
            changed = sorted(after)
            hidden = [key for key in changed if is_forbidden_key(key)]
            for key in hidden:
                del before[key], after[key]
            await record(
                self.session,
                who,
                "venue.profile_updated",
                "venues",
                venue.venue_code,
                before=before,
                after=after | {"changed": changed},
            )
        logger.info(
            "Venue %s profile updated by %s %s: %s",
            venue.venue_code,
            who.type,
            who.id,
            sorted(data),
        )
        return self._out(await self._place(venue_id))

    async def billing(self, member: VenueMember) -> VenueBillingOut:
        venue = (await self._place(member.venue_id)).venue
        spots = founding_spots(venue.category)
        return VenueBillingOut(
            amount_due_paise=0,
            free_months=FREE_MONTHS,
            founding_number=venue.founding_venue_no,
            founding_spots=spots,
            founding_spots_left=max(0, spots - await founding_taken(self.session, venue.category)),
            founding_discount_percent=FOUNDING_DISCOUNT_PERCENT,
            category_name=niche_of(venue.category).label,
        )

    async def _place(self, venue_id: uuid.UUID, *, lock: bool = False) -> _Place:
        query = (
            select(Venue, City.name, Area)
            .join(City, City.id == Venue.city_id)
            .outerjoin(Area, Area.id == Venue.area_id)
            .where(Venue.id == venue_id, Venue.deleted_at.is_(None))
        )
        if lock:
            query = query.with_for_update(of=Venue)
        row = (await self.session.execute(query)).first()
        if row is None:
            raise VenueNotFoundException()
        venue, city, area = row
        areas = await self.session.scalars(
            select(Area).where(Area.city_id == venue.city_id).order_by(Area.name)
        )
        return _Place(venue, city, area, list(areas))

    @staticmethod
    def _out(place: _Place) -> VenueProfileOut:
        venue = place.venue
        return VenueProfileOut(
            venue_code=venue.venue_code,
            name=venue.name,
            category=venue.category,
            category_name=niche_of(venue.category).label,
            scan_code=venue.scan_code,
            status=venue.status,
            city=place.city,
            area_id=place.area.id if place.area else None,
            area=place.area.name if place.area else None,
            address=venue.address,
            landmark=venue.landmark,
            tagline=venue.description,
            full_description=venue.about,
            menu_url=venue.menu_url,
            website_url=venue.website_url,
            instagram_handle=venue.instagram_handle,
            contact_phone=venue.contact_phone,
            amenities=venue.amenities or [],
            visible_on_discover=venue.visible_on_discover,
            opening_hours=venue.opening_hours,
            area_options=[AreaOption(id=a.id, name=a.name) for a in place.areas],
            amenity_options=list(AMENITIES),
        )
