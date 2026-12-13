"""Now-playing metadata for stations that do not put it in the stream.

Most internet-radio streams publish an ICY title that mpv exposes directly.
Some broadcasters (notably WWOZ) leave that empty and publish the current song
through their website instead.  This module contains the small adapter for
those stations.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

WWOZ_PLAYLISTS = "https://www.wwoz.org/api/playlists"
WWOZ_REFRESH = 20.0


def is_wwoz(station_url: str) -> bool:
    return "wwoz" in (station_url or "").casefold()


def parse_wwoz_playlists(data: Any) -> str | None:
    """Return the newest song from WWOZ's playlist payload."""
    if not isinstance(data, list):
        return None
    for item in data:
        if not isinstance(item, dict):
            continue
        artist = str(item.get("ArtistName") or item.get("artist") or "").strip()
        song = str(item.get("SongName") or item.get("song") or "").strip()
        if song:
            return f"{artist} - {song}" if artist else song
    return None


class NowPlayingService:
    """Lazily refreshed, station-specific now-playing text."""

    def __init__(
        self,
        user_agent: str,
        refresh: float = WWOZ_REFRESH,
        timeout: float = 8.0,
    ):
        self.refresh = refresh
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )
        self._title: str | None = None
        self._fetched_at = 0.0
        self._task: asyncio.Task | None = None

    def get(self, station_url: str) -> str | None:
        if not is_wwoz(station_url):
            return None
        now = time.monotonic()
        if now - self._fetched_at >= self.refresh and (
            self._task is None or self._task.done()
        ):
            self._task = asyncio.create_task(
                self._refresh(), name="wwoz-now-playing"
            )
        return self._title

    async def _refresh(self) -> None:
        try:
            response = await self._client.get(WWOZ_PLAYLISTS)
            response.raise_for_status()
            title = parse_wwoz_playlists(response.json())
            if title:
                self._title = title
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("WWOZ now-playing refresh failed: %s", exc)
        finally:
            self._fetched_at = time.monotonic()

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self._client.aclose()
