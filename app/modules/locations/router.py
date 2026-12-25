"""`GET /cities`: the live cities, for the website's city picker and "Use my location".

The website finds the visitor's nearest city itself, in the browser. A visitor's location is never
sent here, so there is nothing to store or log.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.common.dependencies import DBSession, RedisClient
from app.common.http import client_ip
from app.common.schemas import CustomResponse
from app.core import rate_limit
from app.modules.locations.exceptions import CitiesRateLimitedException
from app.modules.locations.repository import CityRepository
from app.modules.locations.schemas import CityOut
from app.modules.locations.service import CityService

router = APIRouter(prefix="/cities", tags=["Cities"])

MAX_REQUESTS_PER_MINUTE = 60
# The same for everyone and changes rarely (a city goes live), so browsers may reuse it briefly.
CACHE_CONTROL = "public, max-age=300"


def get_city_service(session: DBSession) -> CityService:
    return CityService(CityRepository(session))


@router.get(
    "",
    response_model=CustomResponse[list[CityOut]],
    summary="Live cities with their centre, to find the nearest one or pick one",
)
async def list_cities(
    request: Request,
    response: Response,
    redis: RedisClient,
    cities: Annotated[CityService, Depends(get_city_service)],
) -> CustomResponse[list[CityOut]]:
    ip = client_ip(request)
    if ip and not await rate_limit.hit_or_allow(
        redis, f"rl:cities:{ip}", limit=MAX_REQUESTS_PER_MINUTE, window_seconds=60
    ):
        raise CitiesRateLimitedException()
    data = await cities.live_cities()
    response.headers["Cache-Control"] = CACHE_CONTROL
    return CustomResponse(message="OK", data=data)
