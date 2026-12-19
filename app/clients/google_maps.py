"""Reads the pin out of a Google Maps link, opening short links first. No API key, no cost.

Only Google's two short-link hosts are ever requested, and redirects are followed by hand: each
address is checked before it is opened, so a link can't send the server anywhere else.
"""

import asyncio
from urllib.parse import urljoin

import httpx

from app.common.google_maps import Pin, check_google_maps_url, is_short_link, pin_in_url
from app.core.logging import get_logger

logger = get_logger(__name__)

# For the whole lookup: someone is waiting for the form to be sent, and the pin can wait.
TIMEOUT_SECONDS = 3.0
MAX_REDIRECTS = 3


class GoogleMapsClient:
    def __init__(self, http: httpx.AsyncClient | None = None) -> None:
        self._http = http

    async def find_pin(self, url: str) -> Pin | None:
        """None if the link has no exact pin or Google did not answer. Never raises: the pin can
        always be set by an admin."""
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                full = await self._full_link(check_google_maps_url(url))
            return pin_in_url(full)
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError) as exc:
            logger.warning("Google Maps link could not be read: %s", type(exc).__name__)
            return None

    async def _full_link(self, url: str) -> str:
        if not is_short_link(url):
            return url
        if self._http is not None:
            return await self._follow(self._http, url)
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as http:
            return await self._follow(http, url)

    @staticmethod
    async def _follow(http: httpx.AsyncClient, url: str) -> str:
        for _ in range(MAX_REDIRECTS):
            if not is_short_link(url):
                break
            async with http.stream("GET", url, follow_redirects=False) as response:
                target = response.headers.get("location")
            if target is None:
                break
            url = check_google_maps_url(urljoin(url, target))
        return url


def get_google_maps_client() -> GoogleMapsClient:
    """FastAPI dependency. Override it in tests."""
    return GoogleMapsClient()
