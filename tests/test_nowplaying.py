import asyncio

import httpx
import pytest
import respx

from app.nowplaying import (
    WWOZ_PLAYLISTS,
    NowPlayingService,
    is_wwoz,
    parse_wwoz_playlists,
)

PAYLOAD = [
    {
        "ArtistName": "Parliament",
        "SongName": "Mothership Connection (Star Child)",
    },
    {"ArtistName": "Earlier", "SongName": "Old Song"},
]


def test_is_wwoz_matches_stream_urls():
    assert is_wwoz("https://wwoz.streamguys1.com/wwoz-hi.mp3")
    assert not is_wwoz("https://ice1.somafm.com/groovesalad-128-mp3")


def test_parse_wwoz_playlists_uses_newest_entry():
    assert parse_wwoz_playlists(PAYLOAD) == (
        "Parliament - Mothership Connection (Star Child)"
    )
    assert parse_wwoz_playlists([{"SongName": "Instrumental"}]) == "Instrumental"
    assert parse_wwoz_playlists([]) is None
    assert parse_wwoz_playlists({"unexpected": True}) is None


@pytest.mark.asyncio
async def test_now_playing_refreshes_in_background():
    with respx.mock(assert_all_called=False) as router:
        route = router.get(WWOZ_PLAYLISTS).mock(
            return_value=httpx.Response(200, json=PAYLOAD)
        )
        service = NowPlayingService("test-agent", refresh=0)
        try:
            url = "https://wwoz.streamguys1.com/wwoz-hi.mp3"
            assert service.get(url) is None

            title = None
            for _ in range(100):
                title = service.get(url)
                if title:
                    break
                await asyncio.sleep(0.01)

            assert title == "Parliament - Mothership Connection (Star Child)"
            assert route.call_count == 1
            assert service.get("https://example.com/other.mp3") is None
        finally:
            await service.close()


@pytest.mark.asyncio
async def test_now_playing_survives_a_failed_refresh():
    with respx.mock(assert_all_called=False) as router:
        router.get(WWOZ_PLAYLISTS).mock(return_value=httpx.Response(503))
        service = NowPlayingService("test-agent", refresh=0)
        try:
            url = "https://wwoz.streamguys1.com/wwoz-hi.mp3"
            assert service.get(url) is None
            await asyncio.sleep(0.05)
            assert service.get(url) is None
        finally:
            await service.close()
