"""`GET /cities`: the cities the website can show."""

import uuid

from app.common.geo import LngLat
from app.common.schemas import BaseSchema


class CityOut(BaseSchema):
    id: uuid.UUID
    # For `GET /venues/map?city=<slug>` and public addresses: /<slug>/v/<venue>
    slug: str
    name: str
    # The website picks the visitor's nearest city from this; None if it has no coordinates yet.
    center: LngLat | None
