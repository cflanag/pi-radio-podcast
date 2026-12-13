"""SQLite persistence for favourites, podcast progress and cached feeds."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS favorite_stations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    stationuuid TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    url         TEXT NOT NULL,
    favicon     TEXT NOT NULL DEFAULT '',
    country     TEXT NOT NULL DEFAULT '',
    tags        TEXT NOT NULL DEFAULT '',
    codec       TEXT NOT NULL DEFAULT '',
    bitrate     INTEGER NOT NULL DEFAULT 0,
    homepage    TEXT NOT NULL DEFAULT '',
    is_starter  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS favorite_podcasts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_url   TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL,
    image      TEXT NOT NULL DEFAULT '',
    author     TEXT NOT NULL DEFAULT '',
    is_starter INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS podcast_progress (
    episode_url   TEXT PRIMARY KEY,
    feed_url      TEXT NOT NULL DEFAULT '',
    episode_title TEXT NOT NULL DEFAULT '',
    position      REAL NOT NULL DEFAULT 0,
    duration      REAL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feed_cache (
    feed_url   TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artwork_cache (
    query      TEXT PRIMARY KEY,
    image      TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def station_key(stationuuid: str, url: str) -> str:
    """Stable identity for a station, even when the API has no UUID."""
    uuid = (stationuuid or "").strip()
    if uuid:
        return uuid
    return "url:" + hashlib.sha1((url or "").strip().encode()).hexdigest()


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
            self._conn.commit()

    def get_float_setting(self, key: str, default: float) -> float:
        raw = self.get_setting(key)
        try:
            return float(raw) if raw is not None else default
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------ stations
    def _insert_station(self, data: dict[str, Any], starter: bool) -> tuple[dict, bool]:
        url = (data.get("url") or "").strip()
        if not url:
            raise ValueError("station URL is required")
        name = (data.get("name") or "").strip() or url
        uuid = station_key(str(data.get("stationuuid") or ""), url)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM favorite_stations "
                "WHERE stationuuid = ? OR url = ? ORDER BY id LIMIT 1",
                (uuid, url),
            ).fetchone()
            if row:
                return dict(row), False
            cur = self._conn.execute(
                "INSERT INTO favorite_stations "
                "(stationuuid, name, url, favicon, country, tags, codec, bitrate, "
                " homepage, is_starter, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid,
                    name,
                    url,
                    str(data.get("favicon") or ""),
                    str(data.get("country") or ""),
                    str(data.get("tags") or ""),
                    str(data.get("codec") or ""),
                    int(data.get("bitrate") or 0),
                    str(data.get("homepage") or ""),
                    1 if starter else 0,
                    _now(),
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM favorite_stations WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return dict(row), True

    def add_station(self, data: dict[str, Any]) -> dict:
        row, _ = self._insert_station(data, starter=False)
        return row

    def list_stations(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM favorite_stations "
                "ORDER BY is_starter DESC, name COLLATE NOCASE"
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_station(self, station_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM favorite_stations WHERE id = ?", (station_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def restore_starter_stations(self, stations: list[dict]) -> int:
        created = 0
        for item in stations:
            try:
                _, was_created = self._insert_station(item, starter=True)
            except ValueError:
                continue
            created += int(was_created)
        return created

    # ------------------------------------------------------------------ podcasts
    def _insert_podcast(
        self, feed_url: str, title: str, image: str, author: str, starter: bool
    ) -> tuple[dict, bool]:
        feed_url = (feed_url or "").strip()
        if not feed_url:
            raise ValueError("podcast feed URL is required")
        title = (title or "").strip() or feed_url
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM favorite_podcasts WHERE feed_url = ?", (feed_url,)
            ).fetchone()
            if row:
                return dict(row), False
            cur = self._conn.execute(
                "INSERT INTO favorite_podcasts "
                "(feed_url, title, image, author, is_starter, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    feed_url,
                    title,
                    (image or "").strip(),
                    (author or "").strip(),
                    1 if starter else 0,
                    _now(),
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM favorite_podcasts WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return dict(row), True

    def add_podcast(
        self, feed_url: str, title: str, image: str = "", author: str = ""
    ) -> dict:
        row, _ = self._insert_podcast(feed_url, title, image, author, starter=False)
        return row

    def list_podcasts(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM favorite_podcasts "
                "ORDER BY is_starter DESC, title COLLATE NOCASE"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_podcast_by_feed(self, feed_url: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM favorite_podcasts WHERE feed_url = ?", (feed_url,)
            ).fetchone()
        return dict(row) if row else None

    def delete_podcast(self, podcast_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM favorite_podcasts WHERE id = ?", (podcast_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def restore_starter_podcasts(self, podcasts: list[dict]) -> int:
        created = 0
        for item in podcasts:
            try:
                _, was_created = self._insert_podcast(
                    str(item.get("feed_url") or ""),
                    str(item.get("title") or ""),
                    str(item.get("image") or ""),
                    str(item.get("author") or ""),
                    starter=True,
                )
            except ValueError:
                continue
            created += int(was_created)
        return created

    # ------------------------------------------------------------------ progress
    def get_progress(self, episode_url: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM podcast_progress WHERE episode_url = ?",
                (episode_url,),
            ).fetchone()
        return dict(row) if row else None

    def set_progress(
        self,
        episode_url: str,
        feed_url: str,
        episode_title: str,
        position: float,
        duration: float | None,
    ) -> None:
        position = max(0.0, float(position or 0))
        with self._lock:
            self._conn.execute(
                "INSERT INTO podcast_progress "
                "(episode_url, feed_url, episode_title, position, duration, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(episode_url) DO UPDATE SET "
                "  feed_url = excluded.feed_url, "
                "  episode_title = excluded.episode_title, "
                "  position = excluded.position, "
                "  duration = excluded.duration, "
                "  updated_at = excluded.updated_at",
                (
                    episode_url,
                    feed_url or "",
                    episode_title or "",
                    position,
                    duration,
                    _now(),
                ),
            )
            self._conn.commit()

    # ------------------------------------------------------------------ feed cache
    def get_cached_feed(self, feed_url: str, max_age_seconds: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload, fetched_at FROM feed_cache WHERE feed_url = ?",
                (feed_url,),
            ).fetchone()
        if not row:
            return None
        try:
            fetched = datetime.fromisoformat(row["fetched_at"])
        except (TypeError, ValueError):
            return None
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - fetched > timedelta(seconds=max_age_seconds):
            return None
        try:
            return json.loads(row["payload"])
        except (TypeError, ValueError):
            return None

    def cache_feed(self, feed_url: str, payload: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO feed_cache(feed_url, payload, fetched_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(feed_url) DO UPDATE SET "
                "  payload = excluded.payload, fetched_at = excluded.fetched_at",
                (feed_url, json.dumps(payload), _now()),
            )
            self._conn.commit()

    # ------------------------------------------------------------------ artwork
    def get_artwork(self, query: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT query, image, fetched_at FROM artwork_cache WHERE query = ?",
                (query,),
            ).fetchone()
        return dict(row) if row else None

    def set_artwork(self, query: str, image: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO artwork_cache(query, image, fetched_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(query) DO UPDATE SET "
                "  image = excluded.image, fetched_at = excluded.fetched_at",
                (query, image or "", _now()),
            )
            self._conn.commit()
