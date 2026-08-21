from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from .media_identity import MediaSource, TrackRef
from .playback import PlaybackMode
from .unified_library import UnifiedSong
from .user_library import normalize_public_id


_UTC_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def _validate_session_timestamp(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("updated_at_utc must be a string")
    try:
        parsed = datetime.strptime(value, _UTC_TIMESTAMP_FORMAT).replace(
            tzinfo=UTC
        )
    except ValueError as exc:
        raise ValueError("updated_at_utc is not a canonical UTC timestamp") from exc
    if parsed.strftime(_UTC_TIMESTAMP_FORMAT) != value:
        raise ValueError("updated_at_utc is not a canonical UTC timestamp")
    return value


@dataclass(frozen=True, slots=True)
class PlaybackSessionSnapshot:
    """Qt-free durable queue and paused-media restoration boundary."""

    playback_mode: PlaybackMode
    volume: float
    muted: bool
    queue_track_refs: tuple[TrackRef, ...]
    current_queue_position: int | None
    current_track_ref: TrackRef | None
    position_ms: int
    updated_at_utc: str

    def __post_init__(self) -> None:
        if not isinstance(self.playback_mode, PlaybackMode):
            raise TypeError("playback_mode must be PlaybackMode")
        if isinstance(self.volume, bool) or not isinstance(
            self.volume, (int, float)
        ):
            raise TypeError("volume must be a finite number")
        normalized_volume = float(self.volume)
        if not math.isfinite(normalized_volume):
            raise ValueError("volume must be finite")
        if not 0.0 <= normalized_volume <= 1.0:
            raise ValueError("volume must be between 0.0 and 1.0")
        object.__setattr__(self, "volume", normalized_volume)
        if type(self.muted) is not bool:
            raise TypeError("muted must be a bool")
        if not isinstance(self.queue_track_refs, tuple):
            raise TypeError("queue_track_refs must be a tuple")
        for track_ref in self.queue_track_refs:
            self._validate_persistent_track_ref(track_ref, field="queue")
        current_position = self.current_queue_position
        if current_position is not None:
            if type(current_position) is not int:
                raise TypeError("current_queue_position must be an integer or None")
            if not 0 <= current_position < len(self.queue_track_refs):
                raise ValueError("current_queue_position is outside the queue")
        if self.current_track_ref is not None:
            self._validate_persistent_track_ref(
                self.current_track_ref,
                field="current",
            )
        if current_position is not None:
            if self.current_track_ref is None:
                raise ValueError(
                    "a current queue position requires a current TrackRef"
                )
            if (
                self.queue_track_refs[current_position]
                != self.current_track_ref
            ):
                raise ValueError(
                    "current queue item and current TrackRef are inconsistent"
                )
        if type(self.position_ms) is not int or self.position_ms < 0:
            raise ValueError("position_ms must be a non-negative integer")
        if self.current_track_ref is None and self.position_ms != 0:
            raise ValueError("position_ms requires a current TrackRef")
        _validate_session_timestamp(self.updated_at_utc)

    @staticmethod
    def _validate_persistent_track_ref(
        track_ref: TrackRef,
        *,
        field: str,
    ) -> None:
        if not isinstance(track_ref, TrackRef):
            raise TypeError(f"{field} values must be TrackRef")
        if not track_ref.is_persistent:
            raise ValueError(f"{field} TrackRef must be persistent")
        try:
            if track_ref.source is MediaSource.USER:
                canonical = TrackRef.user(
                    normalize_public_id(track_ref.local_id)
                )
            else:
                raise ValueError("unknown persistent media source")
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{field} TrackRef must be canonical"
            ) from exc
        if canonical != track_ref:
            raise ValueError(f"{field} TrackRef must be canonical")


@dataclass(frozen=True, slots=True)
class FavoriteRecord:
    """Qt-independent durable favorite identity and ordering metadata."""

    track_ref: TrackRef
    favorited_at_utc: str
    favorite_order: int

    def __post_init__(self) -> None:
        if not isinstance(self.track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef")
        if not self.track_ref.is_persistent:
            raise ValueError("favorite TrackRef must be persistent")
        if not isinstance(self.favorited_at_utc, str):
            raise TypeError("favorited_at_utc must be a string")
        if type(self.favorite_order) is not int or self.favorite_order <= 0:
            raise ValueError("favorite_order must be a positive integer")


@dataclass(frozen=True, slots=True)
class TrackPlayStats:
    """Qt-independent latest-play state for one persistent TrackRef."""

    track_ref: TrackRef
    last_played_at_utc: str
    last_played_order: int
    play_count: int
    last_counted_at_utc: str | None

    def __post_init__(self) -> None:
        if not isinstance(self.track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef")
        if not self.track_ref.is_persistent:
            raise ValueError("play-stat TrackRef must be persistent")
        if not isinstance(self.last_played_at_utc, str):
            raise TypeError("last_played_at_utc must be a string")
        if type(self.last_played_order) is not int or self.last_played_order <= 0:
            raise ValueError("last_played_order must be a positive integer")
        if type(self.play_count) is not int or self.play_count < 0:
            raise ValueError("play_count must be a non-negative integer")
        if self.last_counted_at_utc is not None and not isinstance(
            self.last_counted_at_utc, str
        ):
            raise TypeError("last_counted_at_utc must be a string or None")


@dataclass(frozen=True, slots=True)
class FavoriteSongSnapshot:
    """Favorite record combined with an optional unified-library snapshot."""

    record: FavoriteRecord
    song: UnifiedSong | None

    def __post_init__(self) -> None:
        if not isinstance(self.record, FavoriteRecord):
            raise TypeError("record must be FavoriteRecord")
        if self.song is not None and not isinstance(self.song, UnifiedSong):
            raise TypeError("song must be UnifiedSong or None")
        if self.song is not None and self.song.track_ref != self.record.track_ref:
            raise ValueError("song and favorite record must identify one track")


@dataclass(frozen=True, slots=True)
class RecentSongSnapshot:
    """Play-stat record combined with an optional unified-library snapshot."""

    record: TrackPlayStats
    song: UnifiedSong | None

    def __post_init__(self) -> None:
        if not isinstance(self.record, TrackPlayStats):
            raise TypeError("record must be TrackPlayStats")
        if self.song is not None and not isinstance(self.song, UnifiedSong):
            raise TypeError("song must be UnifiedSong or None")
        if self.song is not None and self.song.track_ref != self.record.track_ref:
            raise ValueError("song and play-stat record must identify one track")
