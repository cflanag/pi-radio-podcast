import asyncio

import httpx
import pytest
import respx

from app.nowplaying import (
    WALM_API,
    WALM_SITE,
    WWOZ_PLAYLISTS,
    NowPlayingService,
    is_wwoz,
    parse_csrf_token,
    parse_walm_state,
    parse_wwoz_playlists,
    walm_station_key,
)

WWOZ_PAYLOAD = [
    {
        "ArtistName": "Parliament",
        "SongName": "Mothership Connection (Star Child)",
    },
    {"ArtistName": "Earlier", "SongName": "Old Song"},
]

WALM_PAYLOAD = {
    "status": "online",
    "now_playing": {
        "title": "It Creeps Up on You",
        "artist": "Randy Brecker",
        "album": "Toe to Toe",
        "artwork": "static/album_pics/jazz/Randy Brecker_Toe to Toe.webp",
    },
}


def test_is_wwoz_matches_stream_urls():
    assert is_wwoz("https://wwoz.streamguys1.com/wwoz-hi.mp3")
    assert not is_wwoz("https://ice1.somafm.com/groovesalad-128-mp3")


def test_walm_station_key_matches_stream_urls():
    assert walm_station_key("https://icecast.walmradio.com:8443/walm") == "walm1"
    assert walm_station_key("https://icecast.walmradio.com:8443/walm2") == "walm2"
    assert (
        walm_station_key("https://icecast2.walmradio.com:8443/jazz_opus") == "jazz"
    )
    assert (
        walm_station_key("https://icecast.walmradio.com:8443/classic_opus")
        == "classic"
    )
    assert walm_station_key("https://example.com/walm2") is None
    assert walm_station_key("") is None


def test_parse_wwoz_playlists_uses_newest_entry():
    assert parse_wwoz_playlists(WWOZ_PAYLOAD) == (
        "Parliament - Mothership Connection (Star Child)"
    )
    assert parse_wwoz_playlists([{"SongName": "Instrumental"}]) == "Instrumental"
    assert parse_wwoz_playlists([]) is None
    assert parse_wwoz_playlists({"unexpected": True}) is None


def test_parse_csrf_token():
    page = (
        '<html><head><meta name="csrf-token" content="abc123">'
        '</head></html>'
    )
    assert parse_csrf_token(page) == "abc123"
    assert parse_csrf_token("<html></html>") == ""


def test_parse_walm_state_builds_title_and_artwork_url():
    info = parse_walm_state(WALM_PAYLOAD)
    assert info is not None
    assert info["title"] == "Randy Brecker - It Creeps Up on You"
    assert info["image"] == (
        "https://walmradio.com/static/album_pics/jazz/"
        "Randy%20Brecker_Toe%20to%20Toe.webp"
    )


def test_parse_walm_state_does_not_repeat_the_artist():
    info = parse_walm_state(
        {
            "now_playing": {
                "title": "Chopin - Prelude No. 17",
                "artist": "Fryderyk Chopin",
                "artwork": "",
            }
        }
    )
    assert info == {"title": "Chopin - Prelude No. 17", "image": None}


def test_parse_walm_state_rejects_empty_payloads():
    assert parse_walm_state({"now_playing": {}}) is None
    assert parse_walm_state({"now_playing": "nope"}) is None
    assert parse_walm_state("nope") is None


@pytest.mark.asyncio
async def test_first_refresh_runs_on_a_fresh_boot():
    """The first lookup must not wait for the monotonic clock to reach refresh."""
    service = NowPlayingService("test-agent", refresh=3600, clock=lambda: 5.0)
    calls = []

    async def fake_refresh(kind, key):
        calls.append((kind, key))
        service._cache[f"{kind}:{key}"] = {"title": "Song", "image": None}

    service._refresh = fake_refresh
    try:
        url = "https://wwoz.streamguys1.com/wwoz-hi.mp3"
        assert service.get(url) is None
        await service._tasks["wwoz:wwoz"]
        assert calls == [("wwoz", "wwoz")]
        assert service.get(url) == {"title": "Song", "image": None}
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_wwoz_refreshes_in_background():
    with respx.mock(assert_all_called=False) as router:
        route = router.get(WWOZ_PLAYLISTS).mock(
            return_value=httpx.Response(200, json=WWOZ_PAYLOAD)
        )
        service = NowPlayingService("test-agent", refresh=3600)
        try:
            url = "https://wwoz.streamguys1.com/wwoz-hi.mp3"
            assert service.get(url) is None

            info = None
            for _ in range(100):
                info = service.get(url)
                if info:
                    break
                await asyncio.sleep(0.01)

            assert info == {
                "title": "Parliament - Mothership Connection (Star Child)",
                "image": None,
            }
            assert route.call_count == 1
            assert service.get("https://example.com/other.mp3") is None
        finally:
            await service.close()


@pytest.mark.asyncio
async def test_wwoz_survives_a_failed_refresh():
    with respx.mock(assert_all_called=False) as router:
        router.get(WWOZ_PLAYLISTS).mock(return_value=httpx.Response(503))
        service = NowPlayingService("test-agent", refresh=3600)
        try:
            url = "https://wwoz.streamguys1.com/wwoz-hi.mp3"
            assert service.get(url) is None
            await asyncio.sleep(0.05)
            assert service.get(url) is None
        finally:
            await service.close()


@pytest.mark.asyncio
async def test_walm_fetches_a_csrf_token_then_now_playing():
    with respx.mock(assert_all_called=False) as router:
        page_route = router.get(f"{WALM_SITE}/station.php").mock(
            return_value=httpx.Response(
                200, text='<meta name="csrf-token" content="token123">'
            )
        )
        state_route = router.get(WALM_API).mock(
            return_value=httpx.Response(200, json=WALM_PAYLOAD)
        )
        service = NowPlayingService("test-agent", refresh=3600)
        try:
            url = "https://icecast.walmradio.com:8443/walm2"
            assert service.get(url) is None

            info = None
            for _ in range(100):
                info = service.get(url)
                if info:
                    break
                await asyncio.sleep(0.01)

            assert info is not None
            assert info["title"] == "Randy Brecker - It Creeps Up on You"
            assert info["image"].endswith("Toe%20to%20Toe.webp")
            assert page_route.call_count == 1
            assert state_route.calls[0].request.headers["x-csrf-token"] == "token123"
        finally:
            await service.close()


@pytest.mark.asyncio
async def test_walm_refreshes_an_expired_token_once():
    with respx.mock(assert_all_called=False) as router:
        router.get(f"{WALM_SITE}/station.php").mock(
            return_value=httpx.Response(
                200, text='<meta name="csrf-token" content="fresh">'
            )
        )
        state_route = router.get(WALM_API).mock(
            side_effect=[
                httpx.Response(403, json={"error": "forbidden"}),
                httpx.Response(200, json=WALM_PAYLOAD),
            ]
        )
        service = NowPlayingService("test-agent", refresh=3600)
        try:
            url = "https://icecast.walmradio.com:8443/walm2"
            assert service.get(url) is None
            info = None
            for _ in range(100):
                info = service.get(url)
                if info:
                    break
                await asyncio.sleep(0.01)

            assert info is not None
            assert info["title"] == "Randy Brecker - It Creeps Up on You"
            assert state_route.call_count == 2
        finally:
            await service.close()
