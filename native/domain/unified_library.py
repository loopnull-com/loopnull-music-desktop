from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Final

from .media_identity import MediaSource, TrackRef
from .user_library import UserSongStorageMode

DEFAULT_UNIFIED_LIBRARY_PAGE_SIZE: Final = 50
ALL_MEDIA_SOURCES: Final = frozenset(
    (MediaSource.USER, MediaSource.TEMPORARY)
)


def normalize_unified_text(value: str) -> str:
    """Return the shared normalization used by cross-source search and sort."""

    if not isinstance(value, str):
        raise TypeError("value must be a string")
    return unicodedata.normalize("NFKC", value).casefold()


class UnifiedLibrarySort(str, Enum):
    TITLE_ASC = "title_asc"
    TITLE_DESC = "title_desc"
    ARTIST_ASC = "artist_asc"
    ALBUM_ASC = "album_asc"
    SOURCE_ASC = "source_asc"


class UnifiedLibraryErrorCode(str, Enum):
    NO_ERROR = "no_error"
    INVALID_QUERY = "invalid_query"
    USER_SOURCE_ERROR = "user_source_error"
    TEMPORARY_SOURCE_ERROR = "temporary_source_error"
    PATH_RESOLUTION_ERROR = "path_resolution_error"
    DATABASE_CORRUPT = "database_corrupt"
    UNKNOWN_ERROR = "unknown_error"


@dataclass(frozen=True, slots=True)
class UnifiedSong:
    """Immutable Qt-independent row shared by all formal song sources.

    ``duration`` is expressed in milliseconds, matching the existing native
    Qt model contract.
    """

    track_ref: TrackRef
    title: str
    artist: str
    album: str
    duration: int
    resolved_audio_path: Path | None
    resolved_artwork_path: Path | None
    available: bool
    audio_missing: bool
    artwork_missing: bool
    media_name: str
    storage_mode: UserSongStorageMode | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef")
        for name in ("title", "artist", "album", "media_name"):
            if not isinstance(getattr(self, name), str):
                raise TypeError(f"{name} must be a string")
        if "/" in self.media_name or "\\" in self.media_name:
            raise ValueError("media_name must not contain directory information")
        if type(self.duration) is not int or self.duration < 0:
            raise ValueError("duration must be a non-negative integer")
        for name in ("resolved_audio_path", "resolved_artwork_path"):
            value = getattr(self, name)
            if value is not None and (
                not isinstance(value, Path) or not value.is_absolute()
            ):
                raise ValueError(f"{name} must be an absolute Path or None")
        for name in ("available", "audio_missing", "artwork_missing"):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")
        if self.available == self.audio_missing:
            raise ValueError("available must equal not audio_missing")
        if self.resolved_audio_path is None and self.available:
            raise ValueError("available audio requires resolved_audio_path")
        if self.artwork_missing and self.resolved_artwork_path is not None:
            raise ValueError("missing artwork cannot have a resolved path")
        if self.track_ref.source is MediaSource.USER:
            if not isinstance(self.storage_mode, UserSongStorageMode):
                raise ValueError("user songs require storage_mode")
        elif self.storage_mode is not None:
            raise ValueError("only user songs may have storage_mode")

    @property
    def persistent(self) -> bool:
        return self.track_ref.is_persistent

    @property
    def session_scoped(self) -> bool:
        return self.track_ref.is_session_scoped


@dataclass(frozen=True, slots=True)
class UnifiedSongCandidate:
    """Lightweight sortable data that performs no path availability checks."""

    track_ref: TrackRef
    title: str
    artist: str
    album: str
    duration: int
    media_name: str
    locator: object = field(repr=False, compare=False)
    artwork_expected: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef")
        for name in ("title", "artist", "album", "media_name"):
            if not isinstance(getattr(self, name), str):
                raise TypeError(f"{name} must be a string")
        if "/" in self.media_name or "\\" in self.media_name:
            raise ValueError("media_name must not contain directory information")
        if type(self.duration) is not int or self.duration < 0:
            raise ValueError("duration must be a non-negative integer")
        if type(self.artwork_expected) is not bool:
            raise TypeError("artwork_expected must be bool")


@dataclass(frozen=True, slots=True)
class UnifiedLibraryQuery:
    search_text: str = ""
    sources: frozenset[MediaSource] = ALL_MEDIA_SOURCES
    sort_order: UnifiedLibrarySort = UnifiedLibrarySort.TITLE_ASC
    offset: int = 0
    limit: int = DEFAULT_UNIFIED_LIBRARY_PAGE_SIZE

    def __post_init__(self) -> None:
        if not isinstance(self.search_text, str):
            raise TypeError("search_text must be a string")
        if not isinstance(self.sources, frozenset):
            raise TypeError("sources must be a frozenset of MediaSource")
        if any(not isinstance(source, MediaSource) for source in self.sources):
            raise TypeError("sources must contain only MediaSource values")
        if not isinstance(self.sort_order, UnifiedLibrarySort):
            raise TypeError("sort_order must be UnifiedLibrarySort")
        if type(self.offset) is not int:
            raise TypeError("offset must be an integer and not bool")
        if self.offset < 0:
            raise ValueError("offset must be non-negative")
        if type(self.limit) is not int:
            raise TypeError("limit must be an integer and not bool")
        if self.limit <= 0:
            raise ValueError("limit must be a positive integer")
        object.__setattr__(self, "search_text", self.search_text.strip())


@dataclass(frozen=True, slots=True)
class UnifiedLibraryResult:
    items: tuple[UnifiedSong, ...]
    total_count: int
    offset: int
    limit: int
    has_more: bool

    def __post_init__(self) -> None:
        if type(self.items) is not tuple or any(
            not isinstance(item, UnifiedSong) for item in self.items
        ):
            raise TypeError("items must be a tuple of UnifiedSong")
        for name in ("total_count", "offset", "limit"):
            if type(getattr(self, name)) is not int:
                raise TypeError(f"{name} must be an integer and not bool")
        if self.total_count < 0 or self.offset < 0 or self.limit <= 0:
            raise ValueError("result counts and pagination values are invalid")
        if type(self.has_more) is not bool:
            raise TypeError("has_more must be bool")
        if self.has_more != (
            self.offset + len(self.items) < self.total_count
        ):
            raise ValueError("has_more does not match result pagination")
        refs = [item.track_ref for item in self.items]
        if len(refs) != len(set(refs)):
            raise ValueError("items must not contain duplicate TrackRef values")


class UnifiedLibraryError(RuntimeError):
    """Safe atomic query failure with stable source-aware classification."""

    def __init__(
        self,
        code: UnifiedLibraryErrorCode,
        message: str,
        *,
        source: MediaSource | None = None,
    ) -> None:
        if not isinstance(code, UnifiedLibraryErrorCode):
            raise TypeError("code must be UnifiedLibraryErrorCode")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must be a non-empty string")
        if source is not None and not isinstance(source, MediaSource):
            raise TypeError("source must be MediaSource or None")
        super().__init__(message)
        self.code = code
        self.source = source
