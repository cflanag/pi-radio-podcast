"""Runtime configuration, read from environment variables.

Every setting has a sensible default so the app can run from a checkout
without any configuration file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "pi-radio-podcast"

DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / APP_NAME

# radio-browser.info is a volunteer-run, replicated service. Try a few
# mirrors in order so a single outage does not break station search.
DEFAULT_RADIO_HOSTS = (
    "https://de1.api.radio-browser.info",
    "https://de2.api.radio-browser.info",
    "https://at1.api.radio-browser.info",
    "https://nl1.api.radio-browser.info",
)

DEFAULT_USER_AGENT = (
    "pi-radio-podcast/1.2 (+https://github.com/cflanag/pi-radio-podcast)"
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    project_dir: Path
    data_dir: Path
    db_path: Path
    mpv_socket: Path
    alsa_device: str
    alsa_control: str
    radio_api_hosts: tuple[str, ...]
    user_agent: str
    seed_starters: bool
    allow_power: bool
    album_art: bool
    debug: bool

    @property
    def starter_stations_file(self) -> Path:
        return self.project_dir / "data" / "starter_stations.json"

    @property
    def starter_podcasts_file(self) -> Path:
        return self.project_dir / "data" / "starter_podcasts.json"

    @property
    def static_dir(self) -> Path:
        return self.project_dir / "static"


def load_settings() -> Settings:
    project_dir = Path(__file__).resolve().parent.parent
    data_dir = Path(
        os.environ.get("PRP_DATA_DIR", str(DEFAULT_DATA_DIR))
    ).expanduser()
    db_path = Path(os.environ.get("PRP_DB", str(data_dir / "radio.db"))).expanduser()
    mpv_socket = Path(
        os.environ.get("PRP_MPV_SOCKET", "/run/pi-radio-podcast/mpv.sock")
    ).expanduser()

    api_env = os.environ.get("PRP_RADIO_API", "").strip().rstrip("/")
    hosts = (api_env,) if api_env else DEFAULT_RADIO_HOSTS

    return Settings(
        project_dir=project_dir,
        data_dir=data_dir,
        db_path=db_path,
        mpv_socket=mpv_socket,
        alsa_device=os.environ.get("PRP_ALSA_DEVICE", "default").strip() or "default",
        alsa_control=os.environ.get("PRP_ALSA_CONTROL", "").strip(),
        radio_api_hosts=hosts,
        user_agent=os.environ.get("PRP_USER_AGENT", DEFAULT_USER_AGENT).strip()
        or DEFAULT_USER_AGENT,
        seed_starters=_env_bool("PRP_SEED_STARTERS", True),
        allow_power=_env_bool("PRP_ALLOW_POWER", False),
        album_art=_env_bool("PRP_ALBUM_ART", True),
        debug=_env_bool("PRP_DEBUG", False),
    )
