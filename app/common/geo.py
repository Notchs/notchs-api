"""Coordinates in GeoJSON order, shared by the map and the list of cities."""

from decimal import Decimal

# GeoJSON order: [longitude, latitude].
LngLat = tuple[float, float]


def lng_lat(latitude: Decimal | None, longitude: Decimal | None) -> LngLat | None:
    if latitude is None or longitude is None:
        return None
    return (float(longitude), float(latitude))
