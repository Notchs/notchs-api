"""Opening Google Maps short links, with a mocked network."""

import asyncio
from decimal import Decimal

import httpx
import pytest

from app.clients import google_maps
from app.clients.google_maps import MAX_REDIRECTS, GoogleMapsClient

SHORT = "https://maps.app.goo.gl/AbCdEf123"
FULL = "https://www.google.com/maps/place/Kahwa/data=!3d23.019468!4d72.52892"
PIN = (Decimal("23.019468"), Decimal("72.528920"))


def client(redirects: dict[str, str]) -> tuple[GoogleMapsClient, list[str]]:
    """A client whose network answers with these redirects, and the addresses it opened."""
    opened: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        opened.append(url)
        if url in redirects:
            return httpx.Response(302, headers={"location": redirects[url]})
        return httpx.Response(200, text="<html>")

    return GoogleMapsClient(httpx.AsyncClient(transport=httpx.MockTransport(answer))), opened


async def test_opens_a_short_link_and_reads_the_pin() -> None:
    maps, opened = client({SHORT: FULL})

    assert await maps.find_pin(SHORT) == PIN
    assert opened == [SHORT]  # the full link is only read, never opened


async def test_a_full_link_needs_no_network() -> None:
    maps, opened = client({})

    assert await maps.find_pin(FULL) == PIN
    assert opened == []


async def test_follows_one_short_link_to_another() -> None:
    old = "https://goo.gl/maps/AbCdEf123"
    maps, opened = client({old: SHORT, SHORT: FULL})

    assert await maps.find_pin(old) == PIN
    assert opened == [old, SHORT]


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/maps/data=!3d23.019468!4d72.52892",
        "http://169.254.169.254/latest/meta-data",
        "http://www.google.com/maps/data=!3d23.019468!4d72.52892",
        "https://www.google.com/url?q=23.019468,72.52892",
    ],
)
async def test_never_goes_or_trusts_anywhere_but_google_maps(target: str) -> None:
    maps, opened = client({SHORT: target})

    assert await maps.find_pin(SHORT) is None
    assert opened == [SHORT]


async def test_a_link_that_is_not_google_maps_is_never_opened() -> None:
    maps, opened = client({})

    assert await maps.find_pin("https://evil.example/maps") is None
    assert opened == []


async def test_gives_up_on_a_redirect_loop() -> None:
    maps, opened = client({SHORT: SHORT})

    assert await maps.find_pin(SHORT) is None
    assert len(opened) == MAX_REDIRECTS


async def test_a_link_that_does_not_redirect_has_no_pin() -> None:
    maps, _ = client({})

    assert await maps.find_pin(SHORT) is None


async def test_google_being_down_is_not_an_error() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(fail))

    assert await GoogleMapsClient(http).find_pin(SHORT) is None


async def test_a_slow_answer_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(google_maps, "TIMEOUT_SECONDS", 0.01)

    async def hang(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        raise AssertionError("not cut off")

    http = httpx.AsyncClient(transport=httpx.MockTransport(hang))

    assert await GoogleMapsClient(http).find_pin(SHORT) is None
