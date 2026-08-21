from __future__ import annotations

from enum import IntEnum
from typing import Final

from PySide6.QtCore import QModelIndex, QUrl, Qt, Slot

from native.domain.unified_library import UnifiedSong
from native.domain.user_state import FavoriteRecord, FavoriteSongSnapshot

from ._user_state_song_list_model import UserStateSongListModelBase


class FavoriteSongRole(IntEnum):
    TRACK_KEY = int(Qt.ItemDataRole.UserRole) + 1
    SOURCE = TRACK_KEY + 1
    TITLE = SOURCE + 1
    ARTIST = TITLE + 1
    ALBUM = ARTIST + 1
    DURATION_MS = ALBUM + 1
    AUDIO_AVAILABLE = DURATION_MS + 1
    COVER_AVAILABLE = AUDIO_AVAILABLE + 1
    COVER_URL = COVER_AVAILABLE + 1
    FAVORITED_AT_UTC = COVER_URL + 1
    FAVORITE_ORDER = FAVORITED_AT_UTC + 1
    IS_FAVORITE = FAVORITE_ORDER + 1
    DURATION = IS_FAVORITE + 1
    AVAILABLE = DURATION + 1
    ARTWORK_URL = AVAILABLE + 1
    ARTWORK_MISSING = ARTWORK_URL + 1


_ROLE_NAMES: Final = {
    FavoriteSongRole.TRACK_KEY: b"trackKey",
    FavoriteSongRole.SOURCE: b"source",
    FavoriteSongRole.TITLE: b"title",
    FavoriteSongRole.ARTIST: b"artist",
    FavoriteSongRole.ALBUM: b"album",
    FavoriteSongRole.DURATION_MS: b"durationMs",
    FavoriteSongRole.AUDIO_AVAILABLE: b"audioAvailable",
    FavoriteSongRole.COVER_AVAILABLE: b"coverAvailable",
    FavoriteSongRole.COVER_URL: b"coverUrl",
    FavoriteSongRole.FAVORITED_AT_UTC: b"favoritedAtUtc",
    FavoriteSongRole.FAVORITE_ORDER: b"favoriteOrder",
    FavoriteSongRole.IS_FAVORITE: b"isFavorite",
    FavoriteSongRole.DURATION: b"duration",
    FavoriteSongRole.AVAILABLE: b"available",
    FavoriteSongRole.ARTWORK_URL: b"artworkUrl",
    FavoriteSongRole.ARTWORK_MISSING: b"artworkMissing",
}


class FavoriteSongListModel(UserStateSongListModelBase):
    """Paged read-only snapshots ordered by newest durable favorite."""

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
            active_role = FavoriteSongRole(role)
        except (TypeError, ValueError):
            return None
        item = self._items[index.row()]
        if not isinstance(item, FavoriteSongSnapshot):
            return None
        record = item.record
        song = item.song
        if active_role is FavoriteSongRole.TRACK_KEY:
            return record.track_ref.canonical_key
        if active_role is FavoriteSongRole.SOURCE:
            return record.track_ref.source.value
        if active_role is FavoriteSongRole.TITLE:
            return "" if song is None else song.title
        if active_role is FavoriteSongRole.ARTIST:
            return "" if song is None else song.artist
        if active_role is FavoriteSongRole.ALBUM:
            return "" if song is None else song.album
        if active_role is FavoriteSongRole.DURATION_MS:
            return 0 if song is None else song.duration
        if active_role is FavoriteSongRole.AUDIO_AVAILABLE:
            return song is not None and song.available
        if active_role is FavoriteSongRole.COVER_AVAILABLE:
            return song is not None and song.resolved_artwork_path is not None
        if active_role is FavoriteSongRole.COVER_URL:
            return (
                QUrl()
                if song is None or song.resolved_artwork_path is None
                else QUrl.fromLocalFile(str(song.resolved_artwork_path))
            )
        if active_role is FavoriteSongRole.FAVORITED_AT_UTC:
            return record.favorited_at_utc
        if active_role is FavoriteSongRole.FAVORITE_ORDER:
            return record.favorite_order
        if active_role is FavoriteSongRole.IS_FAVORITE:
            return True
        if active_role is FavoriteSongRole.DURATION:
            return 0 if song is None else song.duration
        if active_role is FavoriteSongRole.AVAILABLE:
            return song is not None and song.available
        if active_role is FavoriteSongRole.ARTWORK_URL:
            return (
                QUrl()
                if song is None or song.resolved_artwork_path is None
                else QUrl.fromLocalFile(str(song.resolved_artwork_path))
            )
        if active_role is FavoriteSongRole.ARTWORK_MISSING:
            return song is None or song.resolved_artwork_path is None
        return None

    @Slot(str, bool)
    def synchronizeFavoriteChange(
        self,
        unused_track_key: str,
        unused_is_favorite: bool,
    ) -> None:
        self.refresh()

    def _count_records(self) -> int:
        return self._repository.count_favorites()

    def _list_records(self, offset: int, limit: int) -> list[FavoriteRecord]:
        return self._repository.list_favorites(offset, limit)

    @staticmethod
    def _record_track_ref(record: object):
        if not isinstance(record, FavoriteRecord):
            raise TypeError("favorite page must contain FavoriteRecord")
        return record.track_ref

    @staticmethod
    def _item_track_ref(item: object):
        if not isinstance(item, FavoriteSongSnapshot):
            raise TypeError("favorite items must be FavoriteSongSnapshot")
        return item.record.track_ref

    @staticmethod
    def _build_snapshot(
        record: object,
        song: object | None,
    ) -> FavoriteSongSnapshot:
        if not isinstance(record, FavoriteRecord):
            raise TypeError("record must be FavoriteRecord")
        if song is not None and not isinstance(song, UnifiedSong):
            raise TypeError("song must be UnifiedSong or None")
        return FavoriteSongSnapshot(record=record, song=song)
