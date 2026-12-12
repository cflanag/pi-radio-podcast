"""Request/response models shared by the API routes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


def _http_url(value: str) -> str:
    value = value.strip()
    if not value.lower().startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    return value


class PlayRequest(BaseModel):
    kind: Literal["station", "podcast"]
    url: str
    title: str = ""
    subtitle: str | None = None
    image: str | None = None
    feed_url: str | None = None
    episode_title: str | None = None
    duration: float | None = Field(default=None, ge=0)
    start: float | None = Field(default=None, ge=0)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        return _http_url(value)


class SeekRequest(BaseModel):
    position: float = Field(ge=0)


class SpeedRequest(BaseModel):
    speed: float = Field(ge=0.5, le=3.0)


class VolumeRequest(BaseModel):
    volume: int = Field(ge=0, le=100)


class StationFavoriteIn(BaseModel):
    name: str = ""
    url: str
    stationuuid: str = ""
    favicon: str = ""
    country: str = ""
    tags: str = ""
    codec: str = ""
    bitrate: int = 0
    homepage: str = ""

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        return _http_url(value)

    @field_validator("homepage", "favicon")
    @classmethod
    def _validate_optional_url(cls, value: str) -> str:
        value = (value or "").strip()
        if value and not value.lower().startswith(("http://", "https://")):
            return ""
        return value


class PodcastFeedIn(BaseModel):
    feed_url: str

    @field_validator("feed_url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        return _http_url(value)
