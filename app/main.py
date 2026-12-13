"""FastAPI application: web UI, REST API and mpv lifecycle."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, models
from .artwork import ArtworkService
from .config import Settings, load_settings
from .db import Database
from .nowplaying import NowPlayingService
from .player import MpvClient, MpvError, PlaybackError, Player
from .podcasts import PodcastError, PodcastService
from .radio import RadioBrowser, RadioError
from .system import VolumeManager, power_action

settings: Settings = load_settings()

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        log.warning("could not read %s: %s", path, exc)
        return None


def seed_starters(db: Database, config: Settings) -> None:
    if not config.seed_starters:
        return
    if db.get_setting("starter_seeded") == "1":
        return
    stations = _load_json(config.starter_stations_file)
    podcasts = _load_json(config.starter_podcasts_file)
    if stations is None and podcasts is None:
        log.info("no starter files found; skipping seed")
        return
    station_count = db.restore_starter_stations(stations or [])
    podcast_count = db.restore_starter_podcasts(podcasts or [])
    db.set_setting("starter_seeded", "1")
    log.info(
        "seeded %s starter stations and %s starter podcasts",
        station_count,
        podcast_count,
    )


async def _save_progress(app: FastAPI) -> None:
    player: Player = app.state.player
    current = player.current
    if not current or current.get("kind") != "podcast":
        return
    status = await player.status()
    position = status.get("time_pos")
    if position is None or float(position) <= 0:
        return
    app.state.db.set_progress(
        current.get("url", ""),
        current.get("feed_url", "") or "",
        current.get("episode_title") or current.get("title") or "",
        float(position),
        status.get("duration") or current.get("duration"),
    )


async def _progress_loop(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(10)
        try:
            await _save_progress(app)
        except Exception as exc:  # pragma: no cover - keep the loop alive
            log.debug("progress save failed: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.db_path)
    player = Player(MpvClient(settings.mpv_socket))
    radio = RadioBrowser(settings.radio_api_hosts, settings.user_agent)
    podcasts = PodcastService(db, settings.user_agent)
    volume = VolumeManager(settings.alsa_device, settings.alsa_control)
    artwork = ArtworkService(db, settings.user_agent, enabled=settings.album_art)
    nowplaying = NowPlayingService(settings.user_agent)

    app.state.settings = settings
    app.state.db = db
    app.state.player = player
    app.state.radio = radio
    app.state.podcasts = podcasts
    app.state.volume = volume
    app.state.artwork = artwork
    app.state.nowplaying = nowplaying

    seed_starters(db, settings)
    artwork.start()
    progress_task = asyncio.create_task(_progress_loop(app), name="progress")

    try:
        yield
    finally:
        progress_task.cancel()
        with suppress(asyncio.CancelledError):
            await progress_task
        await radio.close()
        await podcasts.close()
        await nowplaying.close()
        await artwork.close()
        await player.close()
        db.close()


app = FastAPI(
    title="Pi Radio Podcast",
    version=__version__,
    lifespan=lifespan,
    docs_url="/api/docs" if settings.debug else None,
    redoc_url=None,
)

app.mount("/static", StaticFiles(directory=settings.static_dir), name="static")


# --------------------------------------------------------------------- pages
@app.get("/", include_in_schema=False)
async def index() -> FileResponse:
    return FileResponse(settings.static_dir / "index.html")


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest() -> FileResponse:
    return FileResponse(
        settings.static_dir / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@app.get("/favicon.ico", include_in_schema=False)
@app.get("/apple-touch-icon.png", include_in_schema=False)
@app.get("/apple-touch-icon-precomposed.png", include_in_schema=False)
async def touch_icon() -> FileResponse:
    return FileResponse(
        settings.static_dir / "icons" / "apple-touch-icon.png",
        media_type="image/png",
    )


# --------------------------------------------------------------------- status
@app.get("/api/health")
async def health(request: Request) -> dict:
    return {
        "status": "ok",
        "version": __version__,
        "mpv_connected": request.app.state.player.client.connected,
    }


@app.get("/api/status")
async def status(request: Request) -> dict:
    player: Player = request.app.state.player
    state = await player.status()
    state["volume"] = await request.app.state.volume.get()
    state["podcast_speed"] = request.app.state.db.get_float_setting(
        "podcast_speed", 1.0
    )

    now_playing = state.get("icy_title")
    cover_art = None
    if state.get("kind") == "station" and state.get("state") != "idle":
        info = request.app.state.nowplaying.get(state.get("url") or "")
        if info:
            if info.get("title"):
                now_playing = info["title"]
            cover_art = info.get("image") or None
        if not cover_art:
            cover_art = request.app.state.artwork.get_cover(now_playing)
    state["now_playing"] = now_playing
    state["cover_art"] = cover_art
    return state


@app.get("/api/settings")
async def get_settings() -> dict:
    return {
        "version": __version__,
        "allow_power": settings.allow_power,
        "seed_starters": settings.seed_starters,
        "alsa_control": settings.alsa_control or None,
    }


# --------------------------------------------------------------------- radio
@app.get("/api/stations/search")
async def station_search(
    request: Request, q: str = "", limit: int = 30
) -> dict:
    radio: RadioBrowser = request.app.state.radio
    try:
        if q.strip():
            results = await radio.search(q, limit)
        else:
            results = await radio.popular(limit)
    except RadioError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"query": q, "results": results}


# --------------------------------------------------------------------- favourites
@app.get("/api/favorites/stations")
async def list_favorite_stations(request: Request) -> dict:
    return {"stations": request.app.state.db.list_stations()}


@app.post("/api/favorites/stations")
async def add_favorite_station(
    request: Request, payload: models.StationFavoriteIn
) -> dict:
    try:
        station = request.app.state.db.add_station(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"station": station}


@app.delete("/api/favorites/stations/{station_id}")
async def delete_favorite_station(request: Request, station_id: int) -> dict:
    if not request.app.state.db.delete_station(station_id):
        raise HTTPException(status_code=404, detail="favourite not found")
    return {"ok": True}


@app.post("/api/favorites/restore-starters")
async def restore_starter_stations(request: Request) -> dict:
    stations = _load_json(settings.starter_stations_file) or []
    created = request.app.state.db.restore_starter_stations(stations)
    return {"created": created}


@app.get("/api/favorites/podcasts")
async def list_favorite_podcasts(request: Request) -> dict:
    return {"podcasts": request.app.state.db.list_podcasts()}


@app.post("/api/favorites/podcasts")
async def add_favorite_podcast(
    request: Request, payload: models.PodcastFeedIn
) -> dict:
    service: PodcastService = request.app.state.podcasts
    try:
        feed = await service.get_feed(payload.feed_url)
    except PodcastError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    podcast = request.app.state.db.add_podcast(
        payload.feed_url,
        feed.get("title") or payload.feed_url,
        feed.get("image") or "",
        feed.get("author") or "",
    )
    return {"podcast": podcast, "feed": feed}


@app.delete("/api/favorites/podcasts/{podcast_id}")
async def delete_favorite_podcast(request: Request, podcast_id: int) -> dict:
    if not request.app.state.db.delete_podcast(podcast_id):
        raise HTTPException(status_code=404, detail="favourite not found")
    return {"ok": True}


# --------------------------------------------------------------------- podcasts
@app.get("/api/podcasts/search")
async def podcast_search(
    request: Request, q: str = "", limit: int = 25
) -> dict:
    if not q.strip():
        return {"query": q, "results": []}
    service: PodcastService = request.app.state.podcasts
    try:
        results = await service.search(q, limit)
    except PodcastError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"query": q, "results": results}


@app.get("/api/podcasts/feed")
async def podcast_feed(
    request: Request, url: str, force: bool = False
) -> dict:
    service: PodcastService = request.app.state.podcasts
    try:
        feed = await service.get_feed(url, force=force)
    except PodcastError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"feed": feed}


# --------------------------------------------------------------------- playback
@app.post("/api/play")
async def play(request: Request, payload: models.PlayRequest) -> dict:
    await _save_progress(request.app)
    player: Player = request.app.state.player
    db: Database = request.app.state.db

    start = payload.start
    resume_from = None
    if payload.kind == "podcast":
        if start is None:
            progress = db.get_progress(payload.url)
            if progress:
                position = float(progress.get("position") or 0)
                duration = progress.get("duration") or payload.duration
                if position > 5 and (
                    not duration or position < float(duration) - 10
                ):
                    start = position
                    resume_from = position
        speed = db.get_float_setting("podcast_speed", 1.0)
    else:
        start = None
        speed = 1.0

    item = payload.model_dump(exclude={"start"})
    try:
        result = await player.play(item, start=start, speed=speed)
    except PlaybackError as exc:
        raise HTTPException(
            status_code=502, detail=f"stream could not be played: {exc}"
        ) from exc
    except MpvError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "ok": True,
        "loaded": result["loaded"],
        "resume_from": resume_from,
    }


@app.post("/api/pause")
async def pause(request: Request) -> dict:
    await _save_progress(request.app)
    try:
        await request.app.state.player.pause()
    except MpvError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True}


@app.post("/api/resume")
async def resume(request: Request) -> dict:
    try:
        await request.app.state.player.resume()
    except MpvError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True}


@app.post("/api/stop")
async def stop(request: Request) -> dict:
    await _save_progress(request.app)
    try:
        await request.app.state.player.stop()
    except MpvError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True}


@app.post("/api/seek")
async def seek(request: Request, payload: models.SeekRequest) -> dict:
    player: Player = request.app.state.player
    try:
        await player.seek(payload.position)
    except MpvError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    current = player.current
    if current and current.get("kind") == "podcast":
        request.app.state.db.set_progress(
            current.get("url", ""),
            current.get("feed_url", "") or "",
            current.get("episode_title") or current.get("title") or "",
            payload.position,
            current.get("duration"),
        )
    return {"ok": True, "position": payload.position}


@app.post("/api/speed")
async def set_speed(request: Request, payload: models.SpeedRequest) -> dict:
    player: Player = request.app.state.player
    db: Database = request.app.state.db
    db.set_setting("podcast_speed", payload.speed)
    if player.current and player.current.get("kind") == "podcast":
        try:
            await player.set_speed(payload.speed)
        except MpvError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"ok": True, "speed": payload.speed}


# --------------------------------------------------------------------- system
@app.get("/api/system/audio")
async def audio(request: Request) -> dict:
    return await request.app.state.volume.get(force=True)


@app.post("/api/system/volume")
async def set_volume(request: Request, payload: models.VolumeRequest) -> dict:
    try:
        return await request.app.state.volume.set(payload.volume)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def _delayed_power(command: str) -> None:
    await asyncio.sleep(1.0)
    await power_action(command)


@app.post("/api/system/power/{action}", status_code=202)
async def system_power(
    request: Request,
    action: Literal["shutdown", "reboot"],
    background_tasks: BackgroundTasks,
) -> dict:
    if not settings.allow_power:
        raise HTTPException(
            status_code=403,
            detail="power actions are disabled (set PRP_ALLOW_POWER=1)",
        )
    command = "poweroff" if action == "shutdown" else "reboot"
    background_tasks.add_task(_delayed_power, command)
    return {"ok": True, "action": action}
