from __future__ import annotations

from collections.abc import Sequence
from enum import IntEnum
from typing import Final

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    Property,
    QUrl,
    Signal,
    Slot,
    Qt,
)

from native.domain.song import SongAvailability, TemporarySong
from native.services.temporary_song_session import (
    TemporarySongSessionChange,
    TemporarySongSessionChangeKind,
)


class TemporarySongRole(IntEnum):
    IDENTITY = int(Qt.ItemDataRole.UserRole) + 1
    DISPLAY_TITLE = IDENTITY + 1
    FILE_URL = DISPLAY_TITLE + 1
    SOURCE = FILE_URL + 1
    AVAILABILITY = SOURCE + 1
    IS_AVAILABLE = AVAILABILITY + 1
    TITLE = IS_AVAILABLE + 1
    ARTIST = TITLE + 1
    ALBUM = ARTIST + 1
    DURATION = ALBUM + 1
    HAS_EMBEDDED_ARTWORK = DURATION + 1
    BITRATE = HAS_EMBEDDED_ARTWORK + 1
    SAMPLE_RATE = BITRATE + 1
    CHANNELS = SAMPLE_RATE + 1
    TRACK_KEY = CHANNELS + 1
    AVAILABLE = TRACK_KEY + 1
    ARTWORK_URL = AVAILABLE + 1
    ARTWORK_MISSING = ARTWORK_URL + 1


_ROLE_NAMES: Final = {
    TemporarySongRole.IDENTITY: b"identity",
    TemporarySongRole.DISPLAY_TITLE: b"displayTitle",
    TemporarySongRole.FILE_URL: b"fileUrl",
    TemporarySongRole.SOURCE: b"source",
    TemporarySongRole.AVAILABILITY: b"availability",
    TemporarySongRole.IS_AVAILABLE: b"isAvailable",
    TemporarySongRole.TITLE: b"title",
    TemporarySongRole.ARTIST: b"artist",
    TemporarySongRole.ALBUM: b"album",
    TemporarySongRole.DURATION: b"duration",
    TemporarySongRole.HAS_EMBEDDED_ARTWORK: b"hasEmbeddedArtwork",
    TemporarySongRole.BITRATE: b"bitrate",
    TemporarySongRole.SAMPLE_RATE: b"sampleRate",
    TemporarySongRole.CHANNELS: b"channels",
    TemporarySongRole.TRACK_KEY: b"trackKey",
    TemporarySongRole.AVAILABLE: b"available",
    TemporarySongRole.ARTWORK_URL: b"artworkUrl",
    TemporarySongRole.ARTWORK_MISSING: b"artworkMissing",
}


class TemporarySongListModel(QAbstractListModel):
    """Append-only Qt view over songs accepted into the current session."""

    countChanged = Signal()
    totalCountChanged = Signal()
    emptyChanged = Signal()

    def __init__(self, *, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._songs: list[TemporarySong] = []
        self._identities: set[str] = set()

    def roleNames(self) -> dict[int, bytes]:
        return {int(role): name for role, name in _ROLE_NAMES.items()}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._songs)

    def data(
        self,
        index: QModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> object:
        if (
            not index.isValid()
            or index.column() != 0
            or index.row() < 0
            or index.row() >= len(self._songs)
        ):
            return None

        try:
            song_role = TemporarySongRole(role)
        except ValueError:
            return None
        song = self._songs[index.row()]
        metadata = song.metadata
        if metadata is None:
            return None
        if song_role is TemporarySongRole.IDENTITY:
            return song.identity
        if song_role is TemporarySongRole.DISPLAY_TITLE:
            return metadata.title
        if song_role is TemporarySongRole.FILE_URL:
            return QUrl.fromLocalFile(str(song.file_path))
        if song_role is TemporarySongRole.SOURCE:
            return song.source.value
        if song_role is TemporarySongRole.AVAILABILITY:
            return song.availability.value
        if song_role is TemporarySongRole.IS_AVAILABLE:
            return song.availability is SongAvailability.AVAILABLE
        if song_role is TemporarySongRole.TITLE:
            return metadata.title
        if song_role is TemporarySongRole.ARTIST:
            return metadata.display_artist
        if song_role is TemporarySongRole.ALBUM:
            return metadata.album or ""
        if song_role is TemporarySongRole.DURATION:
            return metadata.duration_ms
        if song_role is TemporarySongRole.HAS_EMBEDDED_ARTWORK:
            return metadata.embedded_artwork is not None
        if song_role is TemporarySongRole.BITRATE:
            return metadata.bitrate_bps
        if song_role is TemporarySongRole.SAMPLE_RATE:
            return metadata.sample_rate_hz
        if song_role is TemporarySongRole.CHANNELS:
            return metadata.channels
        if song_role is TemporarySongRole.TRACK_KEY:
            return song.identity
        if song_role is TemporarySongRole.AVAILABLE:
            return song.availability is SongAvailability.AVAILABLE
        if song_role is TemporarySongRole.ARTWORK_URL:
            return QUrl()
        if song_role is TemporarySongRole.ARTWORK_MISSING:
            return True
        return None

    def get_count(self) -> int:
        return len(self._songs)

    count = Property(int, get_count, notify=countChanged, final=True)
    totalCount = Property(int, get_count, notify=totalCountChanged, final=True)

    def get_empty(self) -> bool:
        return not self._songs

    empty = Property(bool, get_empty, notify=emptyChanged, final=True)
    loading = Property(bool, lambda unused_self: False, constant=True, final=True)
    error = Property(bool, lambda unused_self: False, constant=True, final=True)
    hasError = Property(bool, lambda unused_self: False, constant=True, final=True)
    hasMore = Property(bool, lambda unused_self: False, constant=True, final=True)
    errorMessage = Property(
        str,
        lambda unused_self: "",
        constant=True,
        final=True,
    )

    @Slot(result=bool)
    def refresh(self) -> bool:
        """Session changes arrive by signal; refresh is a safe retry hook."""

        return True

    @Slot(result=bool)
    def loadMore(self) -> bool:
        return False

    def append_songs(
        self,
        songs: Sequence[TemporarySong],
    ) -> tuple[TemporarySong, ...]:
        if isinstance(songs, (str, bytes)) or not isinstance(songs, Sequence):
            raise TypeError("songs must be a sequence of TemporarySong values")

        appended: list[TemporarySong] = []
        pending_identities: set[str] = set()
        for song in songs:
            if not isinstance(song, TemporarySong):
                raise TypeError("songs must contain only TemporarySong values")
            if song.metadata is None:
                raise ValueError(
                    "model songs must carry inspected audio metadata"
                )
            if (
                song.identity in self._identities
                or song.identity in pending_identities
            ):
                continue
            appended.append(song)
            pending_identities.add(song.identity)
        if not appended:
            return ()

        first = len(self._songs)
        last = first + len(appended) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._songs.extend(appended)
        self._identities.update(pending_identities)
        self.endInsertRows()
        self.countChanged.emit()
        self.totalCountChanged.emit()
        if first == 0:
            self.emptyChanged.emit()
        return tuple(appended)

    def _reset_songs(self) -> None:
        """Internal test/controller reset; not exposed as a QML slot."""

        if not self._songs:
            return
        self.beginResetModel()
        self._songs.clear()
        self._identities.clear()
        self.endResetModel()
        self.countChanged.emit()
        self.totalCountChanged.emit()
        self.emptyChanged.emit()

    def synchronizeSessionChange(
        self,
        change: TemporarySongSessionChange,
    ) -> None:
        """Keep removals aligned with the process-lifetime Session."""

        if not isinstance(change, TemporarySongSessionChange):
            raise TypeError("change must be TemporarySongSessionChange")
        if change.kind is TemporarySongSessionChangeKind.ADDED:
            # ExternalInputController appends accepted domain objects after the
            # Session mutation completes.
            return
        if change.kind is TemporarySongSessionChangeKind.CLEARED:
            self._reset_songs()
            return
        removed = set(change.identities)
        for row in range(len(self._songs) - 1, -1, -1):
            if self._songs[row].identity not in removed:
                continue
            self.beginRemoveRows(QModelIndex(), row, row)
            song = self._songs.pop(row)
            self._identities.remove(song.identity)
            self.endRemoveRows()
            self.countChanged.emit()
            self.totalCountChanged.emit()
            if not self._songs:
                self.emptyChanged.emit()
