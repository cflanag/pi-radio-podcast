from app.db import Database


def test_station_favorites_dedupe_by_url(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        assert db.list_stations() == []
        station = db.add_station(
            {"name": "Test FM", "url": "https://example.com/stream", "tags": "jazz"}
        )
        assert station["id"] > 0
        assert station["is_starter"] == 0

        duplicate = db.add_station(
            {"name": "Test FM renamed", "url": "https://example.com/stream"}
        )
        assert duplicate["id"] == station["id"]
        assert len(db.list_stations()) == 1

        assert db.delete_station(station["id"]) is True
        assert db.list_stations() == []
        assert db.delete_station(station["id"]) is False
    finally:
        db.close()


def test_settings_and_progress(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        assert db.get_setting("missing") is None
        db.set_setting("starter_seeded", "1")
        assert db.get_setting("starter_seeded") == "1"
        db.set_setting("podcast_speed", "1.5")
        assert db.get_float_setting("podcast_speed", 1.0) == 1.5
        assert db.get_float_setting("bad", 1.0) == 1.0

        assert db.get_progress("https://example.com/ep.mp3") is None
        db.set_progress(
            "https://example.com/ep.mp3", "https://example.com/feed", "Episode", 12.5, 1800
        )
        progress = db.get_progress("https://example.com/ep.mp3")
        assert progress["position"] == 12.5
        assert progress["duration"] == 1800

        db.set_progress(
            "https://example.com/ep.mp3", "https://example.com/feed", "Episode", 30, 1800
        )
        assert db.get_progress("https://example.com/ep.mp3")["position"] == 30
    finally:
        db.close()


def test_podcast_favorites_and_starter_restore(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        podcast = db.add_podcast(
            "https://example.com/feed.xml", "Test Show", "https://example.com/art.jpg", "Me"
        )
        assert podcast["id"] > 0
        assert db.get_podcast_by_feed("https://example.com/feed.xml")["title"] == "Test Show"
        assert db.add_podcast("https://example.com/feed.xml", "Other")["id"] == podcast["id"]

        starters = [
            {"name": "One", "url": "https://example.com/one"},
            {"name": "Two", "url": "https://example.com/two"},
        ]
        assert db.restore_starter_stations(starters) == 2
        assert db.restore_starter_stations(starters) == 0
        assert len(db.list_stations()) == 2
        assert all(station["is_starter"] == 1 for station in db.list_stations())
    finally:
        db.close()


def test_feed_cache_ttl(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        payload = {"title": "Show", "episodes": []}
        db.cache_feed("https://example.com/feed", payload)
        assert db.get_cached_feed("https://example.com/feed", 900) == payload
        assert db.get_cached_feed("https://example.com/feed", 0) is None
    finally:
        db.close()


def test_artwork_cache(tmp_path):
    db = Database(tmp_path / "test.db")
    try:
        assert db.get_artwork("artist - song") is None
        db.set_artwork("artist - song", "https://example.com/cover.jpg")
        row = db.get_artwork("artist - song")
        assert row["image"] == "https://example.com/cover.jpg"
        db.set_artwork("artist - song", "https://example.com/new.jpg")
        assert db.get_artwork("artist - song")["image"] == "https://example.com/new.jpg"
        db.set_artwork("missing - song", "")
        assert db.get_artwork("missing - song")["image"] == ""
    finally:
        db.close()
