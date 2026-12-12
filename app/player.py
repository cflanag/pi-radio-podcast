"""Small async client for mpv's JSON IPC socket, plus player state."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class MpvError(RuntimeError):
    """A command failed or the mpv connection is unusable."""


class PlaybackError(MpvError):
    """mpv reported that a file could not be played."""


class MpvClient:
    def __init__(
        self,
        socket_path: Path,
        connect_timeout: float = 1.0,
        command_timeout: float = 4.0,
    ):
        self.socket_path = Path(socket_path)
        self.connect_timeout = connect_timeout
        self.command_timeout = command_timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._events: asyncio.Queue[dict] = asyncio.Queue()
        self._next_id = 0
        self._write_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()
        self._closed = False

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def ensure_connected(self) -> None:
        if self.connected:
            return
        async with self._connect_lock:
            if self.connected:
                return
            if self._closed:
                raise MpvError("mpv client is closed")
            try:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_unix_connection(str(self.socket_path)),
                    self.connect_timeout,
                )
            except (OSError, asyncio.TimeoutError) as exc:
                raise MpvError(
                    f"cannot connect to mpv at {self.socket_path}: {exc}"
                ) from exc
            self._reader_task = asyncio.create_task(
                self._read_loop(), name="mpv-reader"
            )

    async def _read_loop(self) -> None:
        reader = self._reader
        assert reader is not None
        try:
            while True:
                line = await reader.readline()
                if not line:
                    log.debug("mpv socket closed")
                    break
                try:
                    message = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if "event" in message:
                    await self._events.put(message)
                elif "request_id" in message:
                    future = self._pending.pop(message["request_id"], None)
                    if future is None or future.done():
                        continue
                    if message.get("error") == "success":
                        future.set_result(message.get("data"))
                    else:
                        future.set_exception(
                            MpvError(str(message.get("error") or "mpv command failed"))
                        )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            log.debug("mpv reader stopped: %s", exc)
        finally:
            self._reset()

    def _reset(self) -> None:
        writer, self._writer = self._writer, None
        self._reader = None
        for future in self._pending.values():
            if not future.done():
                future.set_exception(MpvError("mpv connection lost"))
        self._pending.clear()
        if writer is not None:
            with contextlib.suppress(Exception):
                writer.close()
        task = self._reader_task
        self._reader_task = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def command(
        self, *args: Any, timeout: float | None = None
    ) -> Any:
        await self.ensure_connected()
        async with self._write_lock:
            if not self.connected or self._writer is None:
                raise MpvError("mpv is not connected")
            self._next_id += 1
            request_id = self._next_id
            future: asyncio.Future = asyncio.get_running_loop().create_future()
            self._pending[request_id] = future
            payload = (
                json.dumps(
                    {"command": list(args), "request_id": request_id}
                ).encode()
                + b"\n"
            )
            try:
                self._writer.write(payload)
                await self._writer.drain()
            except OSError as exc:
                self._pending.pop(request_id, None)
                self._reset()
                raise MpvError(f"failed to write to mpv: {exc}") from exc

        try:
            return await asyncio.wait_for(
                future, timeout if timeout is not None else self.command_timeout
            )
        except asyncio.TimeoutError:
            self._pending.pop(request_id, None)
            raise MpvError(f"mpv command timed out: {args[0]}") from None

    async def get_property(self, name: str, default: Any = None) -> Any:
        try:
            value = await self.command("get_property", name)
        except MpvError as exc:
            text = str(exc).lower()
            if "property unavailable" in text or "property not found" in text:
                return default
            raise
        return default if value is None else value

    async def set_property(self, name: str, value: Any) -> None:
        await self.command("set_property", name, value)

    def clear_events(self) -> None:
        while True:
            try:
                self._events.get_nowait()
            except asyncio.QueueEmpty:
                return

    async def wait_events(
        self, names: set[str], timeout: float
    ) -> dict | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                event = await asyncio.wait_for(self._events.get(), remaining)
            except asyncio.TimeoutError:
                return None
            if event.get("event") in names:
                return event

    async def close(self) -> None:
        self._closed = True
        writer = self._writer
        if writer is not None:
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()
        task, self._reader_task = self._reader_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self._reset()


class Player:
    """Player facade that remembers what the web UI asked mpv to play."""

    def __init__(self, client: MpvClient):
        self.client = client
        self.current: dict | None = None
        self.speed = 1.0

    def _empty_status(self) -> dict:
        current = self.current or {}
        return {
            "connected": False,
            "state": "idle",
            "title": current.get("title"),
            "subtitle": current.get("subtitle"),
            "kind": current.get("kind"),
            "image": current.get("image"),
            "url": current.get("url"),
            "feed_url": current.get("feed_url"),
            "time_pos": None,
            "duration": current.get("duration"),
            "speed": self.speed,
            "media_title": None,
            "icy_title": None,
        }

    async def status(self) -> dict:
        try:
            idle = bool(await self.client.get_property("idle-active", True))
            paused = bool(await self.client.get_property("pause", False))
            time_pos = await self.client.get_property("time-pos")
            duration = await self.client.get_property("duration")
            media_title = await self.client.get_property("media-title")
            speed = await self.client.get_property("speed", self.speed)
            metadata = await self.client.get_property("metadata", {})
        except MpvError:
            return self._empty_status()

        current = self.current or {}
        icy_title = None
        if not idle and isinstance(metadata, dict):
            icy_title = metadata.get("icy-title") or metadata.get("StreamTitle")

        if idle:
            state = "idle"
        elif paused:
            state = "paused"
        else:
            state = "playing"

        return {
            "connected": True,
            "state": state,
            "title": current.get("title") or (None if idle else media_title),
            "subtitle": current.get("subtitle"),
            "kind": current.get("kind"),
            "image": current.get("image"),
            "url": current.get("url"),
            "feed_url": current.get("feed_url"),
            "time_pos": time_pos,
            "duration": duration if duration is not None else current.get("duration"),
            "speed": float(speed or self.speed),
            "media_title": media_title,
            "icy_title": icy_title,
        }

    async def play(
        self,
        item: dict,
        start: float | None = None,
        speed: float | None = None,
    ) -> dict:
        self.client.clear_events()
        await self.client.command("loadfile", item["url"], "replace")

        loaded = False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 10.0
        while loop.time() < deadline:
            event = await self.client.wait_events(
                {"file-loaded", "end-file"}, max(0.1, deadline - loop.time())
            )
            if event is None:
                break
            if event.get("event") == "file-loaded":
                loaded = True
                break
            if event.get("reason") == "error":
                raise PlaybackError(
                    f"mpv could not play {item['url']}"
                )
            # redirects and stop events can be ignored; keep waiting.

        if loaded and start and start > 0:
            with contextlib.suppress(MpvError):
                await self.client.command("seek", float(start), "absolute")

        chosen_speed = float(speed if speed is not None else 1.0)
        try:
            await self.client.set_property("speed", chosen_speed)
            await self.client.set_property("pause", False)
        except MpvError:
            if not self.client.connected:
                raise

        self.current = dict(item)
        self.speed = chosen_speed
        return {"loaded": loaded, "start": start or 0.0}

    async def pause(self) -> None:
        await self.client.set_property("pause", True)

    async def resume(self) -> None:
        await self.client.set_property("pause", False)

    async def stop(self) -> None:
        await self.client.command("stop")
        self.current = None

    async def seek(self, position: float) -> None:
        await self.client.command("seek", float(position), "absolute")

    async def set_speed(self, speed: float) -> None:
        await self.client.set_property("speed", float(speed))
        self.speed = float(speed)

    async def close(self) -> None:
        await self.client.close()
