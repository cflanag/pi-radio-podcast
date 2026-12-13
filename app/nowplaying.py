"""Now-playing metadata for stations that do not put it in the stream.

Most internet-radio streams publish an ICY title that mpv exposes directly.
Some broadcasters publish the current song (and often the artwork) through
their website instead.  This module adapts those stations:

* WWOZ leaves the ICY title empty and publishes the current song through its
  public playlist feed.
* WALM puts a station suffix in the ICY title but has an API with the exact
  album cover, so use that instead of guessing through iTunes.

``/api/status`` calls :meth:`NowPlayingService.get` on every poll.  That method
only reads cached data; refreshes run in the background at a modest interval.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx

log = logging.getLogger(__name__)

WWOZ_PLAYLISTS = "https://www.wwoz.org/api/playlists"
WALM_SITE = "https://walmradio.com"
WALM_API = f"{WALM_SITE}/api.php"
NOW_PLAYING_REFRESH = 20.0

_META_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)


class NowPlayingError(RuntimeError):
    """A station metadata request failed."""


def is_wwoz(station_url: str) -> bool:
    return "wwoz" in (station_url or "").casefold()


def walm_station_key(station_url: str) -> str | None:
    """Return the WALM API station key for a stream URL, if it is one."""
    try:
        parts = urlsplit(station_url or "")
    except ValueError:
        return None
    host = (parts.hostname or "").casefold()
    if not (host == "walmradio.com" or host.endswith(".walmradio.com")):
        return None
    name = parts.path.rstrip("/").rsplit("/", 1)[-1].casefold()
    name = re.sub(r"_(?:opus|mp3|aac|ogg)$", "", name)
    if name in {"walm", "walm1"}:
        return "walm1"
    if name in {"walm2", "classic", "christmas", "jazz", "otr"}:
        return name
    return None


def _attr(tag: str, name: str) -> str:
    match = re.search(
        rf"""\b{name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""",
        tag,
        re.IGNORECASE,
    )
    if not match:
        return ""
    return next((group for group in match.groups() if group is not None), "")


def parse_csrf_token(page: str) -> str:
    for tag in _META_RE.findall(page):
        if _attr(tag, "name").casefold() == "csrf-token":
            return _attr(tag, "content").strip()
    return ""


def _text(value: Any) -> str:
    return str(value or "").strip()


def _walm_image(value: str) -> str | None:
    if not value:
        return None
    url = urljoin(f"{WALM_SITE}/", value)
    # The site's filenames contain spaces, so make a URL the browser and mpv
    # can both load without relying on per-client auto-encoding.
    return quote(url, safe=":/?&=%") or None


def parse_walm_state(data: Any) -> dict[str, str | None] | None:
    """Parse WALM's ``req=state`` payload into title/artwork."""
    if not isinstance(data, dict):
        return None
    item = data.get("now_playing")
    if not isinstance(item, dict):
        return None
    title = _text(item.get("title"))
    artist = _text(item.get("artist"))
    if not title:
        return None
    label = title
    if (
        artist
        and " - " not in title
        and not title.casefold().startswith(artist.casefold())
    ):
        label = f"{artist} - {title}"
    return {"title": label, "image": _walm_image(_text(item.get("artwork")))}


def parse_wwoz_playlists(data: Any) -> str | None:
    """Return the newest song from WWOZ's playlist payload."""
    if not isinstance(data, list):
        return None
    for item in data:
        if not isinstance(item, dict):
            continue
        artist = _text(item.get("ArtistName") or item.get("artist"))
        song = _text(item.get("SongName") or item.get("song"))
        if song:
            return f"{artist} - {song}" if artist else song
    return None


def _target(station_url: str) -> tuple[str, str] | None:
    key = walm_station_key(station_url)
    if key:
        return ("walm", key)
    if is_wwoz(station_url):
        return ("wwoz", "wwoz")
    return None


class NowPlayingService:
    """Lazily refreshed, station-specific now-playing metadata."""

    def __init__(
        self,
        user_agent: str,
        refresh: float = NOW_PLAYING_REFRESH,
        timeout: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.refresh = refresh
        self._clock = clock
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )
        self._cache: dict[str, dict[str, str | None]] = {}
        self._attempted: dict[str, float] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._walm_tokens: dict[str, str] = {}

    def get(self, station_url: str) -> dict[str, str | None] | None:
        """Return cached metadata, scheduling a refresh when it is stale."""
        target = _target(station_url)
        if target is None:
            return None
        kind, key = target
        cache_key = f"{kind}:{key}"
        now = self._clock()
        attempted = self._attempted.get(cache_key)
        if attempted is None or now - attempted >= self.refresh:
            task = self._tasks.get(cache_key)
            if task is None or task.done():
                self._attempted[cache_key] = now
                self._tasks[cache_key] = asyncio.create_task(
                    self._refresh(kind, key), name=f"now-playing:{cache_key}"
                )
        return self._cache.get(cache_key)

    async def _refresh(self, kind: str, key: str) -> None:
        cache_key = f"{kind}:{key}"
        try:
            if kind == "walm":
                info = await self._walm(key)
            else:
                info = await self._wwoz()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("%s now-playing refresh failed: %s", kind, exc)
            return
        if info:
            self._cache[cache_key] = info

    async def _wwoz(self) -> dict[str, str | None] | None:
        response = await self._client.get(WWOZ_PLAYLISTS)
        response.raise_for_status()
        title = parse_wwoz_playlists(response.json())
        return {"title": title, "image": None} if title else None

    async def _walm(self, key: str) -> dict[str, str | None] | None:
        for attempt in (0, 1):
            token = self._walm_tokens.get(key)
            if not token:
                token = await self._walm_token(key)
            response = await self._client.get(
                WALM_API,
                params={"req": "state", "station": key},
                headers={
                    "X-CSRF-Token": token,
                    "Referer": f"{WALM_SITE}/station.php?station={key}",
                },
            )
            if response.status_code in (401, 403):
                self._walm_tokens.pop(key, None)
                if attempt == 0:
                    continue
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and data.get("error"):
                self._walm_tokens.pop(key, None)
                if attempt == 0:
                    continue
                return None
            return parse_walm_state(data)
        return None

    async def _walm_token(self, key: str) -> str:
        response = await self._client.get(
            f"{WALM_SITE}/station.php", params={"station": key}
        )
        response.raise_for_status()
        token = parse_csrf_token(response.text)
        if not token:
            raise NowPlayingError(f"WALM page for {key} had no CSRF token")
        self._walm_tokens[key] = token
        return token

    async def close(self) -> None:
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self._client.aclose()
