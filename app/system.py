"""ALSA volume control and safe power actions."""

from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import time
from typing import Any

log = logging.getLogger(__name__)

PREFERRED_CONTROLS = ("Digital", "PCM", "Master", "Speaker", "Headphone")
CONTROL_RE = re.compile(r"'([^']+)'")
VOLUME_RE = re.compile(r"\[(\d{1,3})%\]")


def parse_controls(output: str) -> list[str]:
    return CONTROL_RE.findall(output or "")


def parse_volume(output: str) -> int | None:
    matches = VOLUME_RE.findall(output or "")
    if not matches:
        return None
    return max(0, min(100, int(matches[-1])))


def _run(args: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class VolumeManager:
    """Reads and writes the DAC's ALSA mixer control.

    The card name varies between kernels ("Pro" vs "sndrpihifiberry"), so
    the control is discovered from ``/etc/asound.conf``'s default device.
    """

    def __init__(self, device: str = "default", control: str = ""):
        self.device = device
        self.preferred = control.strip()
        self.control: str | None = None
        self._percent: int | None = None
        self._timestamp = 0.0
        self._lock = asyncio.Lock()

    def _detect_sync(self) -> str | None:
        try:
            result = _run(["amixer", "-D", self.device, "scontrols"])
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("cannot run amixer: %s", exc)
            return None
        if result.returncode != 0:
            return None
        controls = parse_controls(result.stdout)
        if not controls:
            return None
        if self.preferred and self.preferred in controls:
            return self.preferred
        for candidate in PREFERRED_CONTROLS:
            if candidate in controls:
                return candidate
        return controls[0]

    def _read_sync(self) -> int | None:
        if not self.control:
            return None
        try:
            result = _run(
                ["amixer", "-D", self.device, "sget", self.control]
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("cannot run amixer: %s", exc)
            return None
        if result.returncode != 0:
            return None
        return parse_volume(result.stdout)

    def _write_sync(self, percent: int) -> bool:
        if not self.control:
            return False
        try:
            result = _run(
                ["amixer", "-D", self.device, "sset", self.control, f"{percent}%"]
            )
            if result.returncode == 0:
                _run(["amixer", "-D", self.device, "sset", self.control, "unmute"])
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("cannot run amixer: %s", exc)
            return False
        return result.returncode == 0

    def snapshot(self) -> dict[str, Any]:
        return {
            "available": self.control is not None,
            "control": self.control,
            "volume": self._percent,
        }

    async def detect(self) -> str | None:
        self.control = await asyncio.to_thread(self._detect_sync)
        return self.control

    async def get(self, force: bool = False, max_age: float = 5.0) -> dict:
        async with self._lock:
            now = time.monotonic()
            if (
                not force
                and self._percent is not None
                and (now - self._timestamp) < max_age
            ):
                return self.snapshot()
            if self.control is None:
                self.control = await asyncio.to_thread(self._detect_sync)
            if self.control is None:
                return {"available": False, "control": None, "volume": None}
            percent = await asyncio.to_thread(self._read_sync)
            if percent is not None:
                self._percent = percent
                self._timestamp = now
            return self.snapshot()

    async def set(self, percent: int) -> dict:
        percent = max(0, min(100, int(percent)))
        async with self._lock:
            if self.control is None:
                self.control = await asyncio.to_thread(self._detect_sync)
            if self.control is None:
                raise RuntimeError(
                    "no ALSA mixer control found; check /etc/asound.conf"
                )
            ok = await asyncio.to_thread(self._write_sync, percent)
            if not ok:
                self.control = None
                raise RuntimeError("amixer could not set the volume")
            self._percent = percent
            self._timestamp = time.monotonic()
            return self.snapshot()


async def power_action(action: str) -> None:
    if action not in {"poweroff", "reboot"}:
        raise ValueError(f"unknown power action: {action}")
    await asyncio.to_thread(
        subprocess.Popen,
        ["/usr/bin/systemctl", action],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
