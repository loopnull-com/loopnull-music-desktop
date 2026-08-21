from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final

MAX_EMBEDDED_ARTWORK_BYTES: Final = 16 * 1024 * 1024
DISPLAY_ARTIST_SEPARATOR: Final = " / "
SUPPORTED_ARTWORK_MIME_TYPES: Final = frozenset(
    {"image/jpeg", "image/png"}
)


class AudioInspectionWarning(str, Enum):
    """Stable non-fatal observations produced while reading audio metadata."""

    MISSING_TITLE = "missing_title"
    MISSING_ARTIST = "missing_artist"
    MISSING_ALBUM = "missing_album"
    UNSUPPORTED_ARTWORK = "unsupported_artwork"
    INVALID_ARTWORK = "invalid_artwork"
    ARTWORK_TOO_LARGE = "artwork_too_large"


class AudioInspectionFailureReason(str, Enum):
    """Stable reasons why an external file could not become a temporary song."""

    NOT_FOUND = "not_found"
    NOT_A_FILE = "not_a_file"
    ACCESS_DENIED = "access_denied"
    INVALID_MP3 = "invalid_mp3"
    UNSUPPORTED_AUDIO = "unsupported_audio"
    METADATA_READ_FAILED = "metadata_read_failed"


@dataclass(frozen=True, slots=True)
class EmbeddedArtwork:
    """Validated in-memory art; import may persist bytes as a managed file."""

    mime_type: str
    data: bytes
    picture_type: int | None
    description: str | None

    def __post_init__(self) -> None:
        if self.mime_type not in SUPPORTED_ARTWORK_MIME_TYPES:
            raise ValueError("mime_type must be a supported normalized MIME type")
        if type(self.data) is not bytes:
            raise TypeError("data must be bytes")
        if not self.data:
            raise ValueError("data must not be empty")
        if len(self.data) > MAX_EMBEDDED_ARTWORK_BYTES:
            raise ValueError("embedded artwork exceeds the configured size limit")
        if self.picture_type is not None and (
            type(self.picture_type) is not int or self.picture_type < 0
        ):
            raise ValueError("picture_type must be a non-negative integer or None")
        if self.description is not None and not isinstance(
            self.description,
            str,
        ):
            raise TypeError("description must be a string or None")


@dataclass(frozen=True, slots=True)
class AudioMetadata:
    """Mutagen-independent metadata for one validated MP3 audio stream."""

    title: str
    artists: tuple[str, ...]
    album: str | None
    duration_ms: int
    bitrate_bps: int | None
    sample_rate_hz: int | None
    channels: int | None
    embedded_artwork: EmbeddedArtwork | None

    def __post_init__(self) -> None:
        if not isinstance(self.title, str):
            raise TypeError("title must be a string")
        if not self.title.strip():
            raise ValueError("title must be non-empty")
        if type(self.artists) is not tuple:
            raise TypeError("artists must be a tuple")
        if any(
            not isinstance(artist, str) or not artist.strip()
            for artist in self.artists
        ):
            raise ValueError("artists must contain only non-empty strings")
        if len(set(self.artists)) != len(self.artists):
            raise ValueError("artists must not contain duplicate values")
        if self.album is not None and (
            not isinstance(self.album, str) or not self.album.strip()
        ):
            raise ValueError("album must be a non-empty string or None")
        if type(self.duration_ms) is not int or self.duration_ms < 0:
            raise ValueError("duration_ms must be a non-negative integer")
        for field_name in ("bitrate_bps", "sample_rate_hz", "channels"):
            value = getattr(self, field_name)
            if value is not None and (type(value) is not int or value <= 0):
                raise ValueError(
                    f"{field_name} must be a positive integer or None"
                )
        if self.embedded_artwork is not None and not isinstance(
            self.embedded_artwork,
            EmbeddedArtwork,
        ):
            raise TypeError("embedded_artwork must be EmbeddedArtwork or None")

    @property
    def display_artist(self) -> str:
        return DISPLAY_ARTIST_SEPARATOR.join(self.artists)


@dataclass(frozen=True, slots=True)
class AudioInspectionResult:
    """Consistent success/failure boundary for one read-only inspection."""

    metadata: AudioMetadata | None
    warnings: tuple[AudioInspectionWarning, ...]
    failure_reason: AudioInspectionFailureReason | None
    message: str

    def __post_init__(self) -> None:
        if type(self.warnings) is not tuple or any(
            not isinstance(warning, AudioInspectionWarning)
            for warning in self.warnings
        ):
            raise TypeError("warnings must be a tuple of AudioInspectionWarning")
        if len(set(self.warnings)) != len(self.warnings):
            raise ValueError("warnings must not contain duplicate values")
        if not isinstance(self.message, str) or not self.message.strip():
            raise ValueError("message must be a non-empty string")
        if self.metadata is None:
            if not isinstance(
                self.failure_reason,
                AudioInspectionFailureReason,
            ):
                raise ValueError("a failed result requires a failure reason")
        else:
            if not isinstance(self.metadata, AudioMetadata):
                raise TypeError("metadata must be AudioMetadata or None")
            if self.failure_reason is not None:
                raise ValueError(
                    "a successful result cannot have a failure reason"
                )

    @property
    def succeeded(self) -> bool:
        return self.metadata is not None

    @classmethod
    def success(
        cls,
        metadata: AudioMetadata,
        *,
        warnings: tuple[AudioInspectionWarning, ...] = (),
        message: str = "MP3 inspection succeeded.",
    ) -> AudioInspectionResult:
        if not isinstance(metadata, AudioMetadata):
            raise TypeError("metadata must be AudioMetadata")
        return cls(
            metadata=metadata,
            warnings=warnings,
            failure_reason=None,
            message=message,
        )

    @classmethod
    def failure(
        cls,
        reason: AudioInspectionFailureReason,
        *,
        message: str,
    ) -> AudioInspectionResult:
        return cls(
            metadata=None,
            warnings=(),
            failure_reason=reason,
            message=message,
        )
