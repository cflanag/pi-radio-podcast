"""Album-art lookup for internet-radio now-playing tracks.

mpv exposes the current ICY title (for example ``Artist - Song``) but not an
image.  The iTunes Search API usually has a matching cover, so lookups run in a
small background worker while ``/api/status`` returns cached results only.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any

import httpx

from .db import Database

log = logging.getLogger(__name__)

ITUNES_SEARCH = "https://itunes.apple.com/search"
FOUND_TTL = 60 * 60 * 24 * 30
MISS_TTL = 60 * 60 * 24
ERROR_TTL = 60 * 5
MIN_LOOKUP_INTERVAL = 10.0
MAX_QUERY_LENGTH = 200
MAX_QUEUE = 1

_WS_RE = re.compile(r"\s+")
_TIME_RE = re.compile(r"\s*[\[(]\d{1,2}:\d{2}(?::\d{2})?[\])]\s*$")
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_ART_SIZE_RE = re.compile(r"/\d+x\d+bb\.(jpg|jpeg|png)$", re.IGNORECASE)
_STREAMTITLE_RE = re.compile(
    r"""^\s*StreamTitle\s*=\s*(['"])(.*)\1\s*;?\s*$""",
    re.IGNORECASE | re.DOTALL,
)
# WALM appends its station name to every ICY title, for example
# "Song by Artist | WALM2 - walmradio.com" or "Song by Artist - Classic Vinyl
# on walmradio.com".  Strip that tail before searching.
_WALM_SUFFIX_RE = re.compile(
    r"\s+(?:\||-)\s+"
    r"(?:(?:WALM\s*\d*|OTR|Classic Vinyl|Christmas|Jazz)\b[^-|]*?)?"
    r"\s*(?:-\s*)?(?:on\s+)?walmradio\.com\s*$",
    re.IGNORECASE,
)


class ArtworkError(RuntimeError):
    """An album-art lookup failed."""


def normalize_track(value: Any) -> str:
    """Clean an ICY title before using it as a search query."""
    text = html.unescape(str(value or ""))
    text = re.sub(r"[\x00-\x1f\x7f]", " ", text)
    text = text.replace("\u2013", " - ").replace("\u2014", " - ")
    text = _WS_RE.sub(" ", text).strip()
    stream_title = _STREAMTITLE_RE.match(text)
    if stream_title:
        text = stream_title.group(2)
    text = _WALM_SUFFIX_RE.sub("", text)
    text = _TIME_RE.sub("", text)
    text = _artist_first(text)
    text = text.strip(" \t-")
    text = text.strip("\"'“”‘’")
    return _WS_RE.sub(" ", text).strip()[:MAX_QUERY_LENGTH]


def _artist_first(text: str) -> str:
    """Turn some stations' ``Song by Artist`` into ``Artist - Song``."""
    if " - " in text:
        return text
    index = text.casefold().rfind(" by ")
    if index <= 0:
        return text
    song = text[:index].strip()
    artist = text[index + 4 :].strip()
    if len(song) < 2 or len(artist) < 2:
        return text
    return f"{artist} - {song}"


def upscale_artwork(url: str, size: int = 600) -> str:
    """Ask Apple's image CDN for a larger version of a 100x100 cover."""
    if not url:
        return ""
    return _ART_SIZE_RE.sub(f"/{size}x{size}bb.\\1", str(url))


def match_score(query: str, candidate: str) -> float:
    """Score how closely an iTunes result matches the stream title.

    Titles normally look like ``Artist - Song``.  Requiring both halves to
    match avoids picking a different song by the same artist, or a generic
    song that happens to share words with a station slogan.
    """
    query_tokens = _TOKEN_RE.findall(query.casefold())
    if len(query_tokens) < 2:
        return 0.0
    query_artist, query_song = _split_parts(query)
    if query_artist:
        candidate_artist, candidate_song = _split_parts(candidate)
        return min(
            _similarity(query_artist, candidate_artist),
            _similarity(query_song, candidate_song),
        )
    return _similarity(query, candidate)


def _split_parts(value: str) -> tuple[str, str]:
    parts = [part.strip() for part in value.split(" - ") if part.strip()]
    if len(parts) >= 2:
        return parts[0], parts[1]
    return "", value.strip()


def _similarity(query: str, candidate: str) -> float:
    query_tokens = _TOKEN_RE.findall(query.casefold())
    candidate_tokens = _TOKEN_RE.findall(candidate.casefold())
    if not query_tokens or not candidate_tokens:
        return 0.0
    query_text = " ".join(query_tokens)
    candidate_text = " ".join(candidate_tokens)
    ratio = SequenceMatcher(None, query_text, candidate_text).ratio()
    overlap = len(set(query_tokens) & set(candidate_tokens)) / len(
        set(query_tokens)
    )
    return min(ratio, overlap)


def pick_artwork(query: str, results: Any) -> str | None:
    """Pick the best matching iTunes result, or None when nothing fits."""
    if not isinstance(results, list):
        return None
    query_artist, _ = _split_parts(query)
    threshold = 0.6 if query_artist else 0.8
    best_url = ""
    best_score = 0.0
    for item in results:
        if not isinstance(item, dict):
            continue
        artist = str(item.get("artistName") or "").strip()
        track = str(item.get("trackName") or "").strip()
        if not track:
            continue
        candidate = f"{artist} - {track}" if artist else track
        score = match_score(query, candidate)
        if score <= best_score:
            continue
        artwork = (
            item.get("artworkUrl600")
            or item.get("artworkUrl100")
            or item.get("artworkUrl60")
        )
        if not artwork:
            continue
        best_score = score
        best_url = str(artwork)
    if best_score < threshold:
        return None
    return upscale_artwork(best_url)


def _timestamp(value: Any) -> float | None:
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


class ArtworkService:
    """Cached, rate-limited iTunes artwork lookups."""

    def __init__(
        self,
        db: Database,
        user_agent: str,
        enabled: bool = True,
        timeout: float = 8.0,
        min_interval: float = MIN_LOOKUP_INTERVAL,
    ):
        self.db = db
        self.enabled = enabled
        self.min_interval = min_interval
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )
        self._memory: dict[str, tuple[float, str | None]] = {}
        self._pending: set[str] = set()
        self._queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue(maxsize=MAX_QUEUE)
        self._worker: asyncio.Task | None = None
        self._last_lookup = 0.0

    def start(self) -> None:
        if self.enabled and self._worker is None:
            self._worker = asyncio.create_task(self._work(), name="artwork")

    def get_cover(self, track: Any, allow_lookup: bool = True) -> str | None:
        """Return cached art immediately, scheduling a lookup when needed."""
        if not self.enabled:
            return None
        query = normalize_track(track)
        if not query or len(_TOKEN_RE.findall(query)) < 2:
            return None

        key = query.casefold()
        now = time.monotonic()
        cached = self._memory.get(key)
        if cached:
            expires, image = cached
            if now < expires:
                return image
            self._memory.pop(key, None)

        row = self.db.get_artwork(key)
        if row:
            fetched = _timestamp(row.get("fetched_at"))
            image = str(row.get("image") or "")
            ttl = FOUND_TTL if image else MISS_TTL
            if fetched is not None:
                age = max(0.0, time.time() - fetched)
                if age <= ttl:
                    self._memory[key] = (now + ttl - age, image or None)
                    return image or None

        if allow_lookup:
            self._enqueue(key, query)
        return None

    def _enqueue(self, key: str, query: str) -> None:
        if key in self._pending:
            return
        self._pending.add(key)
        while True:
            try:
                self._queue.put_nowait((key, query))
                return
            except asyncio.QueueFull:
                try:
                    old_key, _ = self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    self._pending.discard(key)
                    return
                self._pending.discard(old_key)

    async def _work(self) -> None:
        while True:
            key, query = await self._queue.get()
            try:
                delay = self._last_lookup + self.min_interval - time.monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                self._last_lookup = time.monotonic()
                image = await self._lookup(query)
                self.db.set_artwork(key, image or "")
                ttl = FOUND_TTL if image else MISS_TTL
                self._memory[key] = (time.monotonic() + ttl, image)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.debug("artwork lookup for %r failed: %s", query, exc)
                self._memory[key] = (time.monotonic() + ERROR_TTL, None)
            finally:
                self._pending.discard(key)
                self._queue.task_done()

    async def _lookup(self, query: str) -> str | None:
        try:
            response = await self._client.get(
                ITUNES_SEARCH,
                params={
                    "media": "music",
                    "entity": "song",
                    "limit": 10,
                    "term": query,
                },
            )
        except httpx.HTTPError as exc:
            raise ArtworkError(f"iTunes request failed: {exc}") from exc
        if response.status_code in (403, 429):
            raise ArtworkError("iTunes is rate-limiting artwork lookups")
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError as exc:
            raise ArtworkError("iTunes returned invalid JSON") from exc
        return pick_artwork(query, data.get("results") if isinstance(data, dict) else None)

    async def close(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None and not worker.done():
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass
        await self._client.aclose()
