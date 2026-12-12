"""Client for the free radio-browser.info station directory."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from .db import station_key

log = logging.getLogger(__name__)


class RadioError(RuntimeError):
    """The station directory could not be reached."""


def map_station(item: dict[str, Any]) -> dict | None:
    """Normalise one radio-browser.info station record."""
    url = str(item.get("url_resolved") or item.get("url") or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return None
    uuid = str(item.get("stationuuid") or "").strip()
    try:
        bitrate = int(item.get("bitrate") or 0)
    except (TypeError, ValueError):
        bitrate = 0
    return {
        "stationuuid": station_key(uuid, url),
        "name": str(item.get("name") or "").strip() or url,
        "url": url,
        "favicon": str(item.get("favicon") or ""),
        "country": str(item.get("country") or ""),
        "tags": str(item.get("tags") or ""),
        "codec": str(item.get("codec") or ""),
        "bitrate": bitrate,
        "homepage": str(item.get("homepage") or ""),
    }


class RadioBrowser:
    def __init__(
        self,
        hosts: tuple[str, ...],
        user_agent: str,
        timeout: float = 12.0,
        cache_ttl: float = 300.0,
    ):
        self.hosts = tuple(h.rstrip("/") for h in hosts if h)
        self.cache_ttl = cache_ttl
        self._cache: dict[tuple, tuple[float, list[dict]]] = {}
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )

    async def close(self) -> None:
        await self._client.aclose()

    def _cached(self, key: tuple) -> list[dict] | None:
        entry = self._cache.get(key)
        if entry and (time.monotonic() - entry[0]) < self.cache_ttl:
            return entry[1]
        return None

    def _store(self, key: tuple, value: list[dict]) -> list[dict]:
        self._cache[key] = (time.monotonic(), value)
        return value

    async def _get(self, path: str, params: dict | None = None) -> Any:
        last_error: Exception | None = None
        for host in self.hosts:
            try:
                response = await self._client.get(host + path, params=params)
                response.raise_for_status()
                return response.json()
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                log.warning("radio-browser host %s failed: %s", host, exc)
        raise RadioError(
            "radio-browser.info is unreachable; try again shortly"
        ) from last_error

    async def search(self, query: str, limit: int = 30) -> list[dict]:
        query = query.strip()
        limit = max(1, min(int(limit), 60))
        key = ("search", query.lower(), limit)
        cached = self._cached(key)
        if cached is not None:
            return cached
        data = await self._get(
            "/json/stations/search",
            {
                "name": query,
                "limit": limit,
                "hidebroken": "true",
                "order": "clickcount",
                "reverse": "true",
            },
        )
        if not isinstance(data, list):
            raise RadioError("unexpected response from radio-browser.info")
        results = [mapped for item in data if (mapped := map_station(item))]
        return self._store(key, results)

    async def popular(self, limit: int = 24) -> list[dict]:
        limit = max(1, min(int(limit), 60))
        key = ("popular", limit)
        cached = self._cached(key)
        if cached is not None:
            return cached
        data = await self._get(f"/json/stations/topclick/{limit}")
        if not isinstance(data, list):
            raise RadioError("unexpected response from radio-browser.info")
        results = [mapped for item in data if (mapped := map_station(item))]
        return self._store(key, results)
