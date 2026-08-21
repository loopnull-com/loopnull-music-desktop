from __future__ import annotations

from enum import IntEnum
from typing import Final

from PySide6.QtCore import QModelIndex, QUrl, Qt, Slot

from native.domain.unified_library import UnifiedSong
from native.domain.user_state import RecentSongSnapshot, TrackPlayStats

from ._user_state_song_list_model import UserStateSongListModelBase


class RecentSongRole(IntEnum):
    TRACK_KEY = int(Qt.ItemDataRole.UserRole) + 1
    SOURCE = TRACK_KEY + 1
    TITLE = SOURCE + 1
    ARTIST = TITLE + 1
    ALBUM = ARTIST + 1
    DURATION_MS = ALBUM + 1
    AUDIO_AVAILABLE = DURATION_MS + 1
    COVER_AVAILABLE = AUDIO_AVAILABLE + 1
    COVER_URL = COVER_AVAILABLE + 1
    LAST_PLAYED_AT_UTC = COVER_URL + 1
    LAST_PLAYED_ORDER = LAST_PLAYED_AT_UTC + 1
    PLAY_COUNT = LAST_PLAYED_ORDER + 1
    DURATION = PLAY_COUNT + 1
    AVAILABLE = DURATION + 1
    ARTWORK_URL = AVAILABLE + 1
    ARTWORK_MISSING = ARTWORK_URL + 1


_ROLE_NAMES: Final = {
    RecentSongRole.TRACK_KEY: b"trackKey",
    RecentSongRole.SOURCE: b"source",
    RecentSongRole.TITLE: b"title",
    RecentSongRole.ARTIST: b"artist",
    RecentSongRole.ALBUM: b"album",
    RecentSongRole.DURATION_MS: b"durationMs",
    RecentSongRole.AUDIO_AVAILABLE: b"audioAvailable",
    RecentSongRole.COVER_AVAILABLE: b"coverAvailable",
    RecentSongRole.COVER_URL: b"coverUrl",
    RecentSongRole.LAST_PLAYED_AT_UTC: b"lastPlayedAtUtc",
    RecentSongRole.LAST_PLAYED_ORDER: b"lastPlayedOrder",
    RecentSongRole.PLAY_COUNT: b"playCount",
    RecentSongRole.DURATION: b"duration",
    RecentSongRole.AVAILABLE: b"available",
    RecentSongRole.ARTWORK_URL: b"artworkUrl",
    RecentSongRole.ARTWORK_MISSING: b"artworkMissing",
}


class RecentSongListModel(UserStateSongListModelBase):
    """Paged read-only snapshots ordered by latest actual playback start."""

    def roleNames(self) -> dict[int, bytes]:
        return {int(role): name for role, name in _ROLE_NAMES.items()}

    def data(
        self,
        index: QModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> object:
        if (
            not index.isValid()
            or index.column() != 0
            or index.row() < 0
            or index.row() >= len(self._items)
        ):
            return None
        try:
            active_role = RecentSongRole(role)
        except (TypeError, ValueError):
            return None
        item = self._items[index.row()]
        if not isinstance(item, RecentSongSnapshot):
            return None
        record = item.record
        song = item.song
        if active_role is RecentSongRole.TRACK_KEY:
            return record.track_ref.canonical_key
        if active_role is RecentSongRole.SOURCE:
            return record.track_ref.source.value
        if active_role is RecentSongRole.TITLE:
            return "" if song is None else song.title
        if active_role is RecentSongRole.ARTIST:
            return "" if song is None else song.artist
        if active_role is RecentSongRole.ALBUM:
            return "" if song is None else song.album
        if active_role is RecentSongRole.DURATION_MS:
            return 0 if song is None else song.duration
        if active_role is RecentSongRole.AUDIO_AVAILABLE:
            return song is not None and song.available
        if active_role is RecentSongRole.COVER_AVAILABLE:
            return song is not None and song.resolved_artwork_path is not None
        if active_role is RecentSongRole.COVER_URL:
            return (
                QUrl()
                if song is None or song.resolved_artwork_path is None
                else QUrl.fromLocalFile(str(song.resolved_artwork_path))
            )
        if active_role is RecentSongRole.LAST_PLAYED_AT_UTC:
            return record.last_played_at_utc
        if active_role is RecentSongRole.LAST_PLAYED_ORDER:
            return record.last_played_order
        if active_role is RecentSongRole.PLAY_COUNT:
            return record.play_count
        if active_role is RecentSongRole.DURATION:
            return 0 if song is None else song.duration
        if active_role is RecentSongRole.AVAILABLE:
            return song is not None and song.available
        if active_role is RecentSongRole.ARTWORK_URL:
            return (
                QUrl()
                if song is None or song.resolved_artwork_path is None
                else QUrl.fromLocalFile(str(song.resolved_artwork_path))
            )
        if active_role is RecentSongRole.ARTWORK_MISSING:
            return song is None or song.resolved_artwork_path is None
        return None

    @Slot(str)
    def synchronizeRecentPlayChange(self, unused_track_key: str) -> None:
        self.refresh()

    @Slot(str, int)
    def synchronizePlayCountChange(
        self,
        unused_track_key: str,
        unused_play_count: int,
    ) -> None:
        self.refresh()

    def _count_records(self) -> int:
        return self._repository.count_recent_tracks()

    def _list_records(self, offset: int, limit: int) -> list[TrackPlayStats]:
        return self._repository.list_recent_tracks(offset, limit)

    @staticmethod
    def _record_track_ref(record: object):
        if not isinstance(record, TrackPlayStats):
            raise TypeError("recent page must contain TrackPlayStats")
        return record.track_ref

    @staticmethod
    def _item_track_ref(item: object):
        if not isinstance(item, RecentSongSnapshot):
            raise TypeError("recent items must be RecentSongSnapshot")
        return item.record.track_ref

    @staticmethod
    def _build_snapshot(
        record: object,
        song: object | None,
    ) -> RecentSongSnapshot:
        if not isinstance(record, TrackPlayStats):
            raise TypeError("record must be TrackPlayStats")
        if song is not None and not isinstance(song, UnifiedSong):
            raise TypeError("song must be UnifiedSong or None")
        return RecentSongSnapshot(record=record, song=song)
