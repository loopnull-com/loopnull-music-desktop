from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .media_identity import MediaSource, TrackRef


# Narrow import compatibility only. This is the same Enum, not a second type.
PlaybackOrigin = MediaSource


class PlaybackState(str, Enum):
    """Qt-independent playback state exposed by PlaybackService."""

    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"


class PlaybackMode(str, Enum):
    """Stable queue-navigation mode independent of Qt and QML."""

    SEQUENTIAL = "sequential"
    SHUFFLE = "shuffle"
    REPEAT_ONE = "repeat_one"


class PlaybackMediaStatus(str, Enum):
    """Qt-independent loading and buffering state for the current media."""

    NO_MEDIA = "no_media"
    LOADING = "loading"
    LOADED = "loaded"
    STALLED = "stalled"
    BUFFERING = "buffering"
    BUFFERED = "buffered"
    END_OF_MEDIA = "end_of_media"
    INVALID = "invalid"


class PlaybackErrorCode(str, Enum):
    """Stable failure categories for local playback."""

    NO_ERROR = "no_error"
    INVALID_ITEM = "invalid_item"
    FILE_NOT_FOUND = "file_not_found"
    NOT_A_FILE = "not_a_file"
    FILE_UNAVAILABLE = "file_unavailable"
    ACCESS_DENIED = "access_denied"
    RESOURCE_ERROR = "resource_error"
    FORMAT_ERROR = "format_error"
    NETWORK_ERROR = "network_error"
    UNKNOWN_ERROR = "unknown_error"


class PlaybackAudioDeviceState(str, Enum):
    """Availability of the system default audio output."""

    DEFAULT_AVAILABLE = "default_available"
    NO_OUTPUT_DEVICE = "no_output_device"


def _normalize_optional_text(value: str | None, *, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string or None")
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field} must be non-empty or None")
    return normalized


def _normalize_absolute_path(value: Path, *, field: str) -> Path:
    if not isinstance(value, Path):
        raise TypeError(f"{field} must be a Path")
    if not value.is_absolute():
        raise ValueError(f"{field} must be absolute")
    try:
        normalized = value.expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"{field} could not be normalized") from exc
    if not normalized.is_absolute():
        raise ValueError(f"{field} must remain absolute after normalization")
    return normalized


@dataclass(frozen=True, slots=True)
class PlaybackItem:
    """Resolved, repository-independent input for one local media source."""

    track_ref: TrackRef
    media_path: Path
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    artwork_path: Path | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.track_ref, TrackRef):
            raise TypeError("track_ref must be a TrackRef")
        object.__setattr__(
            self,
            "media_path",
            _normalize_absolute_path(self.media_path, field="media_path"),
        )
        for field in ("title", "artist", "album"):
            object.__setattr__(
                self,
                field,
                _normalize_optional_text(getattr(self, field), field=field),
            )
        if self.artwork_path is not None:
            object.__setattr__(
                self,
                "artwork_path",
                _normalize_absolute_path(
                    self.artwork_path,
                    field="artwork_path",
                ),
            )

    @property
    def item_id(self) -> str:
        """Compatibility view of the canonical media identity."""

        return self.track_ref.canonical_key

    @property
    def origin(self) -> MediaSource:
        """Compatibility view of the media source."""

        return self.track_ref.source


@dataclass(frozen=True, slots=True)
class PlaybackError:
    """Technical, non-UI playback failure information."""

    code: PlaybackErrorCode
    technical_detail: str

    def __post_init__(self) -> None:
        if not isinstance(self.code, PlaybackErrorCode):
            raise TypeError("code must be PlaybackErrorCode")
        if self.code is PlaybackErrorCode.NO_ERROR:
            raise ValueError("NO_ERROR is represented by the absence of an error")
        if not isinstance(self.technical_detail, str):
            raise TypeError("technical_detail must be a string")
        if not self.technical_detail.strip():
            raise ValueError("technical_detail must be non-empty")
