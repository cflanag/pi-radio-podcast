"""Podcast discovery (iTunes Search) and RSS feed parsing."""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import html
import re
import time
from datetime import datetime, timezone
from typing import Any

import feedparser
import httpx

from .db import Database

ITUNES_SEARCH = "https://itunes.apple.com/search"
FEED_CACHE_SECONDS = 900
MAX_EPISODES = 80
TAG_RE = re.compile(r"<[^>]+>")


class PodcastError(RuntimeError):
    """A podcast feed or search failed."""


def _clean_text(value: Any, limit: int = 600) -> str:
    text = html.unescape(TAG_RE.sub(" ", str(value or "")))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def parse_duration(value: Any) -> float | None:
    """Parse common podcast duration formats: 3723, "1:02:03", "62:03"."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        return seconds if seconds > 0 else None
    text = str(value).strip()
    if not text:
        return None
    if ":" in text:
        parts = text.split(":")
        try:
            numbers = [float(part) for part in parts]
        except ValueError:
            return None
        seconds = 0.0
        for number in numbers:
            seconds = seconds * 60 + number
        return seconds if seconds > 0 else None
    try:
        seconds = float(text)
    except ValueError:
        return None
    return seconds if seconds > 0 else None


def _image_url(value: Any) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return str(value.get("href") or value.get("url") or "")
    return ""


def _entry_timestamp(entry: Any) -> float | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return float(calendar.timegm(parsed))
            except (TypeError, ValueError, OverflowError):
                continue
    return None


def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(
        timespec="seconds"
    )


def _enclosure(entry: Any) -> str:
    for enclosure in entry.get("enclosures", []) or []:
        href = str(enclosure.get("href") or "").strip()
        if href.lower().startswith(("http://", "https://")):
            return href
    for link in entry.get("links", []) or []:
        if link.get("rel") == "enclosure":
            href = str(link.get("href") or "").strip()
            if href.lower().startswith(("http://", "https://")):
                return href
    return ""


def parse_feed(content: bytes, feed_url: str) -> dict:
    """Parse RSS/Atom bytes into the JSON shape used by the API."""
    parsed = feedparser.parse(content)
    feed = parsed.get("feed") or {}
    title = _clean_text(feed.get("title") or "")
    if not title and not parsed.get("entries"):
        raise PodcastError("that URL does not look like a podcast feed")

    image = _image_url(feed.get("image")) or _image_url(feed.get("itunes_image"))
    author = _clean_text(
        feed.get("author")
        or feed.get("itunes_author")
        or feed.get("publisher")
        or "",
        200,
    )
    description = _clean_text(
        feed.get("subtitle") or feed.get("summary") or feed.get("description") or ""
    )

    decorated: list[tuple[float | None, int, dict]] = []
    for index, entry in enumerate(parsed.get("entries", [])[:MAX_EPISODES]):
        url = _enclosure(entry)
        if not url:
            continue
        duration = parse_duration(
            entry.get("itunes_duration")
            or entry.get("podcast_duration")
            or entry.get("duration")
        )
        timestamp = _entry_timestamp(entry)
        episode_image = (
            _image_url(entry.get("image"))
            or _image_url(entry.get("itunes_image"))
            or image
        )
        decorated.append(
            (
                timestamp,
                index,
                {
                    "id": hashlib.sha1(url.encode()).hexdigest()[:16],
                    "title": _clean_text(entry.get("title") or "", 300)
                    or "Untitled episode",
                    "url": url,
                    "published": _iso(timestamp),
                    "duration": duration,
                    "image": episode_image,
                    "description": _clean_text(entry.get("summary") or "", 400),
                },
            )
        )

    # Newest first when dates exist; keep feed order otherwise.
    decorated.sort(key=lambda row: (row[0] is None, -(row[0] or 0.0), row[1]))
    episodes = [row[2] for row in decorated]

    return {
        "feed_url": feed_url,
        "title": title or feed_url,
        "author": author,
        "image": image,
        "description": description,
        "episodes": episodes,
    }


class PodcastService:
    def __init__(
        self,
        db: Database,
        user_agent: str,
        timeout: float = 15.0,
        search_cache_ttl: float = 300.0,
    ):
        self.db = db
        self.search_cache_ttl = search_cache_ttl
        self._search_cache: dict[tuple, tuple[float, list[dict]]] = {}
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def search(self, query: str, limit: int = 25) -> list[dict]:
        query = query.strip()
        if not query:
            return []
        limit = max(1, min(int(limit), 50))
        key = (query.lower(), limit)
        cached = self._search_cache.get(key)
        if cached and time.monotonic() - cached[0] < self.search_cache_ttl:
            return cached[1]
        try:
            response = await self._client.get(
                ITUNES_SEARCH,
                params={"media": "podcast", "term": query, "limit": limit},
            )
        except httpx.HTTPError as exc:
            raise PodcastError(f"podcast search failed: {exc}") from exc
        if response.status_code == 403:
            raise PodcastError(
                "iTunes is rate-limiting podcast search; try again in a minute"
            )
        response.raise_for_status()
        data = response.json()
        results: list[dict] = []
        for item in data.get("results", []) or []:
            feed_url = str(item.get("feedUrl") or "").strip()
            if not feed_url.lower().startswith(("http://", "https://")):
                continue
            results.append(
                {
                    "feed_url": feed_url,
                    "title": str(
                        item.get("collectionName")
                        or item.get("trackName")
                        or feed_url
                    ),
                    "author": str(item.get("artistName") or ""),
                    "image": str(
                        item.get("artworkUrl600")
                        or item.get("artworkUrl100")
                        or ""
                    ),
                    "genre": str(item.get("primaryGenreName") or ""),
                    "episode_count": item.get("trackCount"),
                }
            )
        self._search_cache[key] = (time.monotonic(), results)
        return results

    async def get_feed(self, feed_url: str, force: bool = False) -> dict:
        feed_url = feed_url.strip()
        if not feed_url.lower().startswith(("http://", "https://")):
            raise PodcastError("feed URL must start with http:// or https://")
        if not force:
            cached = self.db.get_cached_feed(feed_url, FEED_CACHE_SECONDS)
            if cached:
                return cached
        try:
            response = await self._client.get(feed_url)
        except httpx.HTTPError as exc:
            raise PodcastError(f"could not fetch feed: {exc}") from exc
        if response.status_code >= 400:
            raise PodcastError(
                f"feed returned HTTP {response.status_code}"
            )
        try:
            payload = await asyncio.to_thread(
                parse_feed, response.content, feed_url
            )
        except PodcastError:
            raise
        except Exception as exc:  # pragma: no cover - feedparser is defensive
            raise PodcastError(f"could not parse feed: {exc}") from exc
        self.db.cache_feed(feed_url, payload)
        return payload
