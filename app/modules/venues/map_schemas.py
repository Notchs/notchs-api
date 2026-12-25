"""`GET /venues/map`: a city's places as GeoJSON, ready to use as a MapLibre source. Open places,
then the temporarily closed ones (`is_open: false`, to grey out)."""

from typing import Literal

from app.common.geo import LngLat
from app.common.schemas import BaseSchema


class MapPoint(BaseSchema):
    type: Literal["Point"] = "Point"
    coordinates: LngLat


class MapVenueProperties(BaseSchema):
    """Only what a pin and its popup need. Nothing about owners, billing or customers."""

    venue_code: str
    name: str
    # With the city's slug, the venue page: /<city>/v/<slug>
    slug: str
    category: str
    area: str | None
    # Its rank among the open places of its kind in the city (venues/ranking.py); None until it
    # has counting visits, and while it is temporarily closed. Visit counts are never sent.
    rank: int | None
    # False: temporarily closed by the team (paused). Shown greyed out; it takes no Notchs. The
    # reason is never public. (Defaults to True so a map cached before this field still reads.)
    is_open: bool = True


class MapVenueFeature(BaseSchema):
    type: Literal["Feature"] = "Feature"
    geometry: MapPoint
    properties: MapVenueProperties


class MapVenueCollection(BaseSchema):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[MapVenueFeature]


class MapCity(BaseSchema):
    slug: str
    name: str
    # Where to centre the map first; None if the city has no coordinates yet.
    center: LngLat | None


class VenueMapOut(BaseSchema):
    city: MapCity
    # Ranked places first, best first, then the unranked ones A to Z.
    venues: MapVenueCollection
