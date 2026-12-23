"""Google Maps links that venues paste: which ones we accept, and the pin inside one.

No network here. Short links (Google Maps' Share button) are opened by app/clients/google_maps.py.
"""

import re
from decimal import Decimal, InvalidOperation
from typing import Annotated, NamedTuple
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import AfterValidator, Field

MAX_MAPS_URL_LENGTH = 500

# Exact hosts only, so a look-alike domain can never pass.
_SHORT_HOSTS = {"maps.app.goo.gl"}  # what Google Maps' Share button produces
_GOO_GL_HOSTS = {"goo.gl", "www.goo.gl"}  # older short links, /maps/... only
_MAPS_HOSTS = {"maps.google.com", "maps.google.co.in"}
_GOOGLE_HOSTS = {"google.com", "www.google.com", "google.co.in", "www.google.co.in"}


class Pin(NamedTuple):
    latitude: Decimal
    longitude: Decimal


def check_google_maps_url(value: str) -> str:
    url = value.strip()
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host:
        raise ValueError("Paste the https:// link from Google Maps' Share button")
    is_maps = (
        host in _SHORT_HOSTS
        or host in _MAPS_HOSTS
        or (host in _GOO_GL_HOSTS | _GOOGLE_HOSTS and parts.path.startswith("/maps"))
    )
    if not is_maps:
        raise ValueError("This is not a Google Maps link")
    return url


GoogleMapsUrl = Annotated[
    str, Field(max_length=MAX_MAPS_URL_LENGTH), AfterValidator(check_google_maps_url)
]


def is_short_link(url: str) -> bool:
    """A link that only redirects to the real one."""
    return (urlsplit(url).hostname or "").lower() in _SHORT_HOSTS | _GOO_GL_HOSTS


_NUMBER = r"-?\d{1,3}\.\d+"
# The place's own pin, e.g. `!3d23.0194684!4d72.5289203`.
_PLACE_PIN = re.compile(rf"!3d({_NUMBER})!4d({_NUMBER})")
# A dropped pin: /maps/search/23.01,+72.52 or /maps/place/23.01,72.52
_PATH_PIN = re.compile(rf"/maps/(?:search|place)/({_NUMBER}),[ +]*({_NUMBER})(?:/|$)")
_QUERY_PIN = re.compile(rf"(?:loc:)?({_NUMBER}),\s*({_NUMBER})")


def pin_in_url(url: str) -> Pin | None:
    """The exact place a full Google Maps link points at, or None.

    `@23.02,72.52` in a link is only where the map was scrolled to, often streets away from the
    place, so it is never used. Nor is a link with several places in it (directions, say).
    """
    parts = urlsplit(url)
    places = set(_PLACE_PIN.findall(unquote(url)))
    if places:
        return _pin(*places.pop()) if len(places) == 1 else None
    if match := _PATH_PIN.search(unquote(parts.path)):
        return _pin(*match.groups())
    query = parse_qs(parts.query)
    for name in ("q", "query"):
        if match := _QUERY_PIN.fullmatch(query.get(name, [""])[0].strip()):
            return _pin(*match.groups())
    return None


def _pin(latitude: str, longitude: str) -> Pin | None:
    """Rounded to 6 decimals (about 10 cm), as the database keeps them."""
    try:
        lat, lng = (round(Decimal(value), 6) for value in (latitude, longitude))
    except InvalidOperation:
        return None
    if abs(lat) > 90 or abs(lng) > 180:
        return None
    return Pin(lat, lng)
