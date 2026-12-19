from collections.abc import Sequence

from sqlalchemy import select

from app.common.repository import BaseRepository
from app.modules.locations.models import City, CityStatus


class CityRepository(BaseRepository[City]):
    model = City

    async def list_live(self) -> Sequence[City]:
        """Live cities in display order: `sort_order`, then A to Z."""
        query = (
            select(City)
            .where(City.status == CityStatus.LIVE)
            .order_by(City.sort_order, City.name, City.id)
        )
        return (await self.session.scalars(query)).all()
