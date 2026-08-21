from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from enum import IntEnum

from PySide6.QtCore import (
    QAbstractListModel,
    QByteArray,
    QModelIndex,
    Property,
    Qt,
    QUrl,
    Signal,
    Slot,
)

from native.domain.media_identity import MediaSource, TrackRef
from native.domain.queue import QueueEntry
from native.services.queue import QueueService
from native.services.unified_library import UnifiedLibraryService


class QueueListRole(IntEnum):
    ENTRY_ID = Qt.ItemDataRole.UserRole + 1
    TRACK_KEY = Qt.ItemDataRole.UserRole + 2
    SOURCE = Qt.ItemDataRole.UserRole + 3
    TITLE = Qt.ItemDataRole.UserRole + 4
    ARTIST = Qt.ItemDataRole.UserRole + 5
    ALBUM = Qt.ItemDataRole.UserRole + 6
    ARTWORK_URL = Qt.ItemDataRole.UserRole + 7
    DURATION = Qt.ItemDataRole.UserRole + 8
    AVAILABLE = Qt.ItemDataRole.UserRole + 9
    CURRENT = Qt.ItemDataRole.UserRole + 10
    INDEX = Qt.ItemDataRole.UserRole + 11
    OCCURRENCE = Qt.ItemDataRole.UserRole + 12
    OCCURRENCE_COUNT = Qt.ItemDataRole.UserRole + 13
    MOVABLE = Qt.ItemDataRole.UserRole + 14
    REMOVABLE = Qt.ItemDataRole.UserRole + 15


@dataclass(frozen=True, slots=True)
class _QueueRow:
    entry_id: str
    track_ref: TrackRef
    title: str
    artist: str
    album: str
    artwork_url: QUrl
    duration: int
    available: bool
    occurrence: int = 1
    occurrence_count: int = 1


class QueueListModel(QAbstractListModel):
    """Signal-driven QML projection of QueueService occurrence identities."""

    countChanged = Signal()
    currentIndexChanged = Signal()

    def __init__(
        self,
        queue_service: QueueService,
        unified_library: UnifiedLibraryService,
        *,
        logger: logging.Logger | None = None,
        parent=None,
    ) -> None:
        if not isinstance(queue_service, QueueService):
            raise TypeError("queue_service must be QueueService")
        if not isinstance(unified_library, UnifiedLibraryService):
            raise TypeError("unified_library must be UnifiedLibraryService")
        super().__init__(parent)
        self._queue = queue_service
        self._unified_library = unified_library
        self._logger = logger or logging.getLogger(__name__)
        self._rows = self._build_rows(queue_service.entries)
        self._current_index = queue_service.current_index
        self._connect_queue()

    @property
    def queue_service(self) -> QueueService:
        return self._queue

    @property
    def unified_library(self) -> UnifiedLibraryService:
        return self._unified_library

    def roleNames(self) -> dict[int, QByteArray]:  # noqa: N802 - Qt API
        return {
            int(QueueListRole.ENTRY_ID): QByteArray(b"entryId"),
            int(QueueListRole.TRACK_KEY): QByteArray(b"trackKey"),
            int(QueueListRole.SOURCE): QByteArray(b"source"),
            int(QueueListRole.TITLE): QByteArray(b"title"),
            int(QueueListRole.ARTIST): QByteArray(b"artist"),
            int(QueueListRole.ALBUM): QByteArray(b"album"),
            int(QueueListRole.ARTWORK_URL): QByteArray(b"artworkUrl"),
            int(QueueListRole.DURATION): QByteArray(b"duration"),
            int(QueueListRole.AVAILABLE): QByteArray(b"available"),
            int(QueueListRole.CURRENT): QByteArray(b"current"),
            int(QueueListRole.INDEX): QByteArray(b"queueIndex"),
            int(QueueListRole.OCCURRENCE): QByteArray(b"occurrence"),
            int(QueueListRole.OCCURRENCE_COUNT): QByteArray(b"occurrenceCount"),
            int(QueueListRole.MOVABLE): QByteArray(b"movable"),
            int(QueueListRole.REMOVABLE): QByteArray(b"removable"),
        }

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row_number = index.row()
        row = self._rows[row_number]
        if role == Qt.ItemDataRole.DisplayRole:
            return row.title
        values = {
            int(QueueListRole.ENTRY_ID): row.entry_id,
            int(QueueListRole.TRACK_KEY): row.track_ref.canonical_key,
            int(QueueListRole.SOURCE): row.track_ref.source.value,
            int(QueueListRole.TITLE): row.title,
            int(QueueListRole.ARTIST): row.artist,
            int(QueueListRole.ALBUM): row.album,
            int(QueueListRole.ARTWORK_URL): row.artwork_url,
            int(QueueListRole.DURATION): row.duration,
            int(QueueListRole.AVAILABLE): row.available,
            int(QueueListRole.CURRENT): row_number == self._current_index,
            int(QueueListRole.INDEX): row_number,
            int(QueueListRole.OCCURRENCE): row.occurrence,
            int(QueueListRole.OCCURRENCE_COUNT): row.occurrence_count,
            int(QueueListRole.MOVABLE): len(self._rows) > 1,
            int(QueueListRole.REMOVABLE): True,
        }
        return values.get(role)

    def get_count(self) -> int:
        return len(self._rows)

    count = Property(int, get_count, notify=countChanged, final=True)

    def get_current_index(self) -> int:
        return self._current_index

    currentIndex = Property(
        int,
        get_current_index,
        notify=currentIndexChanged,
        final=True,
    )

    @Slot(int, result=str)
    def entryIdAt(self, row: int) -> str:
        if type(row) is not int or not 0 <= row < len(self._rows):
            return ""
        return self._rows[row].entry_id

    @Slot(int, result=str)
    def titleAt(self, row: int) -> str:
        if type(row) is not int or not 0 <= row < len(self._rows):
            return ""
        return self._rows[row].title

    @Slot(str, result=int)
    def indexOfEntry(self, entry_id: str) -> int:
        if not isinstance(entry_id, str) or not entry_id:
            return -1
        return next(
            (
                index
                for index, row in enumerate(self._rows)
                if row.entry_id == entry_id
            ),
            -1,
        )

    @Slot(str)
    def refreshTrack(self, track_key: str) -> None:
        try:
            track_ref = TrackRef.parse(track_key)
        except (TypeError, ValueError):
            return
        changed: list[int] = []
        entries = {entry.entry_id: entry for entry in self._queue.entries}
        for index, row in enumerate(self._rows):
            if row.track_ref != track_ref:
                continue
            entry = entries.get(row.entry_id)
            if entry is None:
                continue
            refreshed = self._row_from_entry(entry)
            refreshed = replace(
                refreshed,
                occurrence=row.occurrence,
                occurrence_count=row.occurrence_count,
            )
            if refreshed != row:
                self._rows[index] = refreshed
                changed.append(index)
        for index in changed:
            model_index = self.index(index, 0)
            self.dataChanged.emit(model_index, model_index)

    def _connect_queue(self) -> None:
        self._queue.entryAdded.connect(self._on_entry_added)
        self._queue.entriesAdded.connect(self._on_entries_added)
        self._queue.entryRemoved.connect(self._on_entry_removed)
        self._queue.entryMoved.connect(self._on_entry_moved)
        self._queue.queueReset.connect(self._on_queue_reset)
        self._queue.currentIndexChanged.connect(self._on_current_index_changed)

    @Slot(str, int)
    def _on_entry_added(self, unused_entry_id: str, index: int) -> None:
        entries = self._queue.entries
        if not 0 <= index < len(entries):
            self._reset_from_service()
            return
        self.beginInsertRows(QModelIndex(), index, index)
        self._rows.insert(index, self._row_from_entry(entries[index]))
        self.endInsertRows()
        self._refresh_occurrences()
        self.countChanged.emit()

    @Slot(int, int)
    def _on_entries_added(self, first_index: int, count: int) -> None:
        entries = self._queue.entries
        if count <= 0 or not 0 <= first_index <= len(entries) - count:
            self._reset_from_service()
            return
        last_index = first_index + count - 1
        self.beginInsertRows(QModelIndex(), first_index, last_index)
        self._rows[first_index:first_index] = [
            self._row_from_entry(entry)
            for entry in entries[first_index : first_index + count]
        ]
        self.endInsertRows()
        self._refresh_occurrences()
        self.countChanged.emit()

    @Slot(str, int)
    def _on_entry_removed(self, entry_id: str, index: int) -> None:
        if (
            not 0 <= index < len(self._rows)
            or self._rows[index].entry_id != entry_id
        ):
            self._reset_from_service()
            return
        self.beginRemoveRows(QModelIndex(), index, index)
        self._rows.pop(index)
        self.endRemoveRows()
        self._refresh_occurrences()
        self.countChanged.emit()

    @Slot(str, int, int)
    def _on_entry_moved(
        self,
        entry_id: str,
        source_index: int,
        target_index: int,
    ) -> None:
        if (
            not 0 <= source_index < len(self._rows)
            or not 0 <= target_index < len(self._rows)
            or self._rows[source_index].entry_id != entry_id
        ):
            self._reset_from_service()
            return
        destination = target_index + 1 if target_index > source_index else target_index
        if not self.beginMoveRows(
            QModelIndex(),
            source_index,
            source_index,
            QModelIndex(),
            destination,
        ):
            self._reset_from_service()
            return
        row = self._rows.pop(source_index)
        self._rows.insert(target_index, row)
        self.endMoveRows()
        self._refresh_occurrences()
        self._emit_all_changed((QueueListRole.INDEX,))

    @Slot()
    def _on_queue_reset(self) -> None:
        self._reset_from_service()

    @Slot(int)
    def _on_current_index_changed(self, current_index: int) -> None:
        previous = self._current_index
        self._current_index = current_index
        for row in {previous, current_index}:
            if 0 <= row < len(self._rows):
                model_index = self.index(row, 0)
                self.dataChanged.emit(
                    model_index,
                    model_index,
                    [int(QueueListRole.CURRENT)],
                )
        if previous != current_index:
            self.currentIndexChanged.emit()

    def _reset_from_service(self) -> None:
        previous_count = len(self._rows)
        previous_current = self._current_index
        self.beginResetModel()
        self._rows = self._build_rows(self._queue.entries)
        self._current_index = self._queue.current_index
        self.endResetModel()
        if len(self._rows) != previous_count:
            self.countChanged.emit()
        if self._current_index != previous_current:
            self.currentIndexChanged.emit()

    def _build_rows(self, entries: tuple[QueueEntry, ...]) -> list[_QueueRow]:
        rows = [self._row_from_entry(entry) for entry in entries]
        return self._with_occurrences(rows)

    def _row_from_entry(self, entry: QueueEntry) -> _QueueRow:
        song = None
        try:
            song = self._unified_library.resolve(entry.track_ref)
        except Exception:
            self._logger.exception(
                "Could not resolve queue display data for track=%r",
                entry.track_ref.canonical_key,
            )
        item = entry.item
        if song is not None:
            artwork_url = (
                QUrl()
                if song.resolved_artwork_path is None
                else QUrl.fromLocalFile(str(song.resolved_artwork_path))
            )
            return _QueueRow(
                entry_id=entry.entry_id,
                track_ref=entry.track_ref,
                title=song.title,
                artist=song.artist,
                album=song.album,
                artwork_url=artwork_url,
                duration=song.duration,
                available=entry.item is not None and song.available,
            )
        artwork_url = (
            QUrl()
            if item is None or item.artwork_path is None
            else QUrl.fromLocalFile(str(item.artwork_path))
        )
        return _QueueRow(
            entry_id=entry.entry_id,
            track_ref=entry.track_ref,
            title="" if item is None else item.title or "",
            artist="" if item is None else item.artist or "",
            album="" if item is None else item.album or "",
            artwork_url=artwork_url,
            duration=0,
            available=(
                item is not None
                and entry.track_ref.source is MediaSource.TEMPORARY
            ),
        )

    @staticmethod
    def _with_occurrences(rows: list[_QueueRow]) -> list[_QueueRow]:
        totals: dict[TrackRef, int] = {}
        seen: dict[TrackRef, int] = {}
        for row in rows:
            totals[row.track_ref] = totals.get(row.track_ref, 0) + 1
        result: list[_QueueRow] = []
        for row in rows:
            number = seen.get(row.track_ref, 0) + 1
            seen[row.track_ref] = number
            result.append(
                replace(
                    row,
                    occurrence=number,
                    occurrence_count=totals[row.track_ref],
                )
            )
        return result

    def _refresh_occurrences(self) -> None:
        refreshed = self._with_occurrences(self._rows)
        changed = [
            index
            for index, (before, after) in enumerate(zip(self._rows, refreshed))
            if (
                before.occurrence != after.occurrence
                or before.occurrence_count != after.occurrence_count
            )
        ]
        self._rows = refreshed
        for index in changed:
            model_index = self.index(index, 0)
            self.dataChanged.emit(
                model_index,
                model_index,
                [
                    int(QueueListRole.OCCURRENCE),
                    int(QueueListRole.OCCURRENCE_COUNT),
                ],
            )
        self._emit_all_changed((QueueListRole.MOVABLE, QueueListRole.INDEX))

    def _emit_all_changed(self, roles: tuple[QueueListRole, ...]) -> None:
        if not self._rows:
            return
        self.dataChanged.emit(
            self.index(0, 0),
            self.index(len(self._rows) - 1, 0),
            [int(role) for role in roles],
        )
