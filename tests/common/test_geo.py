from decimal import Decimal

from app.common.geo import lng_lat


def test_longitude_comes_first_as_geojson_wants() -> None:
    assert lng_lat(Decimal("23.022505"), Decimal("72.571365")) == (72.571365, 23.022505)


def test_half_a_coordinate_is_no_coordinate() -> None:
    assert lng_lat(Decimal("23.0"), None) is None
    assert lng_lat(None, Decimal("72.5")) is None
