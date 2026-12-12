import httpx
import pytest
import respx

from app.radio import RadioBrowser, RadioError, map_station

STATION = {
    "stationuuid": "abc-123",
    "name": "Jazz FM",
    "url": "http://insecure.example/stream",
    "url_resolved": "https://secure.example/stream",
    "favicon": "https://secure.example/icon.png",
    "country": "United Kingdom",
    "tags": "jazz,smooth",
    "codec": "MP3",
    "bitrate": 128,
    "homepage": "https://secure.example/",
}


def test_map_station_prefers_resolved_url_and_hashes_missing_uuid():
    station = map_station(STATION)
    assert station["url"] == "https://secure.example/stream"
    assert station["stationuuid"] == "abc-123"

    without_uuid = map_station({**STATION, "stationuuid": ""})
    assert without_uuid["stationuuid"].startswith("url:")


def test_map_station_rejects_non_http_url():
    assert map_station({"name": "Bad", "url": "file:///etc/passwd"}) is None


@pytest.mark.asyncio
async def test_search_falls_back_to_the_next_host():
    with respx.mock(assert_all_called=False) as router:
        router.get(
            "https://de1.api.radio-browser.info/json/stations/search"
        ).mock(side_effect=httpx.ConnectError("no route"))
        router.get(
            "https://de2.api.radio-browser.info/json/stations/search"
        ).mock(return_value=httpx.Response(200, json=[STATION]))
        radio = RadioBrowser(
            (
                "https://de1.api.radio-browser.info",
                "https://de2.api.radio-browser.info",
            ),
            "test-agent",
        )
        try:
            results = await radio.search("jazz")
        finally:
            await radio.close()

    assert len(results) == 1
    assert results[0]["name"] == "Jazz FM"


@pytest.mark.asyncio
async def test_search_raises_when_all_hosts_fail():
    with respx.mock(assert_all_called=False) as router:
        router.get("https://de1.api.radio-browser.info/json/stations/search").mock(
            side_effect=httpx.ConnectError("no route")
        )
        radio = RadioBrowser(("https://de1.api.radio-browser.info",), "test-agent")
        try:
            with pytest.raises(RadioError):
                await radio.search("jazz")
        finally:
            await radio.close()
