from app.common.geo import lng_lat
from app.modules.locations.repository import CityRepository
from app.modules.locations.schemas import CityOut


class CityService:
    def __init__(self, repo: CityRepository) -> None:
        self.repo = repo

    async def live_cities(self) -> list[CityOut]:
        return [
            CityOut(
                id=city.id,
                slug=city.slug,
                name=city.name,
                center=lng_lat(city.latitude, city.longitude),
            )
            for city in await self.repo.list_live()
        ]
