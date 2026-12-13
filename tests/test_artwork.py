import asyncio

import httpx
import pytest
import respx

from app.artwork import (
    ITUNES_SEARCH,
    ArtworkService,
    match_score,
    normalize_track,
    pick_artwork,
    upscale_artwork,
)
from app.db import Database

RESULTS = {
    "resultCount": 2,
    "results": [
        {
            "artistName": "Parliament",
            "trackName": "Mothership Connection (Star Child)",
            "artworkUrl100": (
                "https://is1-ssl.mzstatic.com/image/thumb/Music118/v4/b3/dc/3a/"
                "cover/100x100bb.jpg"
            ),
        },
        {
            "artistName": "Some Other Band",
            "trackName": "Completely Different",
            "artworkUrl100": "https://example.com/other/100x100bb.jpg",
        },
    ],
}


def test_normalize_track_cleans_icy_titles():
    assert normalize_track("  Artist \u2013 Song  ") == "Artist - Song"
    assert normalize_track('"Artist - Song"') == "Artist - Song"
    assert normalize_track("Artist - Song (12:34)") == "Artist - Song"
    assert normalize_track(None) == ""


def test_normalize_track_handles_walm_stream_titles():
    assert normalize_track(
        "Revive Us Again by Joslin Grove Choral Society | WALM2 - walmradio.com"
    ) == "Joslin Grove Choral Society - Revive Us Again"
    assert normalize_track(
        "You've Always Been (Acoustic) by Unspoken - walmradio.com"
    ) == "Unspoken - You've Always Been (Acoustic)"
    assert normalize_track(
        "China Doll by Leroy Anderson - Classic Vinyl on walmradio.com"
    ) == "Leroy Anderson - China Doll"
    assert normalize_track(
        "Andy Kirk - THE LADY WHO SWINGS THE BAND | OTR on walmradio.com"
    ) == "Andy Kirk - THE LADY WHO SWINGS THE BAND"


def test_normalize_track_unwraps_streamtitle_and_keeps_hyphenated_titles():
    assert normalize_track("StreamTitle='Artist - Song';") == "Artist - Song"
    assert normalize_track("Stand by Me - Ben E. King") == "Stand by Me - Ben E. King"
    assert normalize_track("Artist - Song - walmradio.com") == "Artist - Song"


def test_upscale_artwork():
    url = "https://example.com/cover/100x100bb.jpg"
    assert upscale_artwork(url) == "https://example.com/cover/600x600bb.jpg"
    assert upscale_artwork("https://example.com/plain.jpg") == (
        "https://example.com/plain.jpg"
    )


def test_match_score_prefers_the_right_song():
    exact = match_score(
        "Parliament - Mothership Connection (Star Child)",
        "Parliament - Mothership Connection (Star Child)",
    )
    other = match_score(
        "Parliament - Mothership Connection (Star Child)",
        "Some Other Band - Completely Different",
    )
    assert exact > 0.9
    assert other < 0.55


def test_match_score_handles_album_suffixes_and_versions():
    assert (
        match_score(
            "Parliament - Mothership Connection (Star Child) - Mothership Connection",
            "Parliament - Mothership Connection (Star Child)",
        )
        == 1.0
    )
    assert match_score(
        "Parliament - Mothership Connection (Star Child)",
        "Parliament - Mothership Connection (Star Child) [Live/1977]",
    ) > 0.8


def test_match_score_rejects_station_slogans():
    # "WWOZ New Orleans" shares words with a real song, but is not one.
    assert (
        pick_artwork(
            "WWOZ New Orleans",
            [{"artistName": "Kid Rock", "trackName": "New Orleans",
              "artworkUrl100": "https://example.com/kid/100x100bb.jpg"}],
        )
        is None
    )
    # A bare song title needs a much closer match than a full artist - title.
    assert match_score("New Orleans", "Kid Rock - New Orleans") < 0.8
    assert match_score("New Orleans", "New Orleans") == 1.0


def test_pick_artwork_returns_upscaled_match():
    art = pick_artwork(
        "Parliament - Mothership Connection (Star Child)",
        RESULTS["results"],
    )
    assert art == (
        "https://is1-ssl.mzstatic.com/image/thumb/Music118/v4/b3/dc/3a/"
        "cover/600x600bb.jpg"
    )


def test_pick_artwork_rejects_poor_matches():
    assert pick_artwork("Artist - Song", RESULTS["results"]) is None
    assert pick_artwork("Artist - Song", []) is None
    assert pick_artwork("Artist - Song", "nope") is None


@pytest.mark.asyncio
async def test_artwork_service_looks_up_and_caches(tmp_path):
    db = Database(tmp_path / "test.db")
    with respx.mock(assert_all_called=False) as router:
        route = router.get(ITUNES_SEARCH).mock(
            return_value=httpx.Response(200, json=RESULTS)
        )
        service = ArtworkService(db, "test-agent", min_interval=0)
        service.start()
        try:
            title = "Parliament - Mothership Connection (Star Child)"
            assert service.get_cover(title) is None

            art = None
            for _ in range(100):
                art = service.get_cover(title)
                if art:
                    break
                await asyncio.sleep(0.01)

            assert art is not None
            assert art.endswith("/600x600bb.jpg")
            cached = db.get_artwork(title.casefold())
            assert cached is not None
            assert cached["image"] == art
            assert route.call_count == 1

            # The in-memory cache answers immediately without another request.
            assert service.get_cover(title) == art
            assert route.call_count == 1
        finally:
            await service.close()
    db.close()


@pytest.mark.asyncio
async def test_artwork_service_can_be_disabled(tmp_path):
    db = Database(tmp_path / "test.db")
    service = ArtworkService(db, "test-agent", enabled=False)
    try:
        assert service.get_cover("Artist - Song") is None
        assert db.get_artwork("artist - song") is None
    finally:
        await service.close()
        db.close()
