import asyncio
import json

import pytest

from app.player import MpvClient, Player


class FakeMpv:
    """A tiny mpv IPC server good enough for the client's commands."""

    def __init__(self, path):
        self.path = path
        self.server = None
        self.commands: list[list] = []
        self.writers = set()

    async def start(self):
        self.server = await asyncio.start_unix_server(
            self._handle, path=str(self.path)
        )

    async def _handle(self, reader, writer):
        self.writers.add(writer)
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                message = json.loads(line)
                command = message.get("command", [])
                self.commands.append(command)
                await self._respond(writer, message.get("request_id"), command)
        finally:
            self.writers.discard(writer)
            writer.close()

    async def _respond(self, writer, request_id, command):
        operation = command[0] if command else ""
        if operation == "get_property":
            values = {
                "idle-active": False,
                "pause": False,
                "time-pos": 12.5,
                "duration": 1800.0,
                "media-title": "Test stream",
                "speed": 1.0,
                "metadata": {"icy-title": "Artist - Song"},
            }
            property_name = command[1]
            if property_name in values:
                await self._send(
                    writer,
                    {
                        "request_id": request_id,
                        "error": "success",
                        "data": values[property_name],
                    },
                )
            else:
                await self._send(
                    writer,
                    {"request_id": request_id, "error": "property unavailable"},
                )
            return

        await self._send(
            writer, {"request_id": request_id, "error": "success"}
        )
        if operation == "loadfile":
            await self._send(writer, {"event": "file-loaded"})

    async def _send(self, writer, payload):
        writer.write(json.dumps(payload).encode() + b"\n")
        await writer.drain()

    async def stop(self):
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
        for writer in list(self.writers):
            writer.close()


@pytest.mark.asyncio
async def test_status_and_play(tmp_path):
    socket_path = tmp_path / "mpv.sock"
    fake = FakeMpv(socket_path)
    await fake.start()
    client = MpvClient(socket_path)
    player = Player(client)
    try:
        status = await player.status()
        assert status["connected"] is True
        assert status["state"] == "playing"
        assert status["time_pos"] == 12.5
        assert status["duration"] == 1800.0
        assert status["icy_title"] == "Artist - Song"

        result = await player.play(
            {
                "kind": "podcast",
                "url": "https://example.com/episode.mp3",
                "title": "Episode",
                "feed_url": "https://example.com/feed.xml",
                "duration": 1800,
            },
            start=42,
            speed=1.2,
        )
        assert result["loaded"] is True
        assert ["loadfile", "https://example.com/episode.mp3", "replace"] in fake.commands
        assert ["seek", 42.0, "absolute"] in fake.commands
        assert ["set_property", "speed", 1.2] in fake.commands
        assert ["set_property", "pause", False] in fake.commands
        assert player.current["title"] == "Episode"

        await player.stop()
        assert player.current is None
        assert ["stop"] in fake.commands
    finally:
        await client.close()
        await fake.stop()


@pytest.mark.asyncio
async def test_status_is_disconnected_without_socket(tmp_path):
    client = MpvClient(tmp_path / "missing.sock", connect_timeout=0.2)
    player = Player(client)
    try:
        status = await player.status()
        assert status["connected"] is False
        assert status["state"] == "idle"
    finally:
        await client.close()
