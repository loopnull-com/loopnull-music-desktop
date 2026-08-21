from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal

from native.domain.playback import PlaybackItem
from native.domain.queue import QueueEntry, TrackRef

_MAX_ID_GENERATION_ATTEMPTS = 8


class QueueIdGenerationError(RuntimeError):
    """A queue entry identity could not be generated safely."""


class QueueService(QObject):
    """Own an ordered, process-lifetime playback queue and its cursor."""

    entryAdded = Signal(str, int)
    entriesAdded = Signal(int, int)
    entryRemoved = Signal(str, int)
    entryMoved = Signal(str, int, int)
    queueReset = Signal()
    currentEntryChanged = Signal(object)
    currentIndexChanged = Signal(int)
    countChanged = Signal(int)
    isEmptyChanged = Signal(bool)
    currentEntryRemoved = Signal(str, int)

    def __init__(
        self,
        *,
        entry_id_factory: Callable[[], str] | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        application = QCoreApplication.instance()
        if application is None:
            raise RuntimeError(
                "QueueService requires an existing Qt application"
            )
        current_thread = QThread.currentThread()
        if current_thread != application.thread():
            raise RuntimeError(
                "QueueService must be created on the Qt application thread"
            )
        if parent is not None:
            if not isinstance(parent, QObject):
                raise TypeError("parent must be a QObject or None")
            if parent.thread() != current_thread:
                raise RuntimeError(
                    "QueueService parent must belong to the application thread"
                )
        if entry_id_factory is not None and not callable(entry_id_factory):
            raise TypeError("entry_id_factory must be callable or None")

        super().__init__(parent)
        self._entry_id_factory = (
            self._default_entry_id
            if entry_id_factory is None
            else entry_id_factory
        )
        self._logger = logger or logging.getLogger(__name__)
        self._entries: list[QueueEntry] = []
        self._issued_entry_ids: set[str] = set()
        self._current_entry_id: str | None = None

    @staticmethod
    def _default_entry_id() -> str:
        return str(uuid4())

    @property
    def entries(self) -> tuple[QueueEntry, ...]:
        return tuple(self._entries)

    @property
    def count(self) -> int:
        return len(self._entries)

    @property
    def is_empty(self) -> bool:
        return not self._entries

    @property
    def current_entry(self) -> QueueEntry | None:
        index = self._find_index(self._current_entry_id)
        return None if index < 0 else self._entries[index]

    @property
    def current_item(self) -> PlaybackItem | None:
        entry = self.current_entry
        return None if entry is None else entry.item

    @property
    def current_entry_id(self) -> str | None:
        return self._current_entry_id

    @property
    def current_index(self) -> int:
        return self._find_index(self._current_entry_id)

    def enqueue(self, item: PlaybackItem) -> QueueEntry:
        entries = self._prepare_entries(self._validate_items((item,)))
        entry = entries[0]
        was_empty = self.is_empty
        index = self.count
        self._entries.append(entry)
        self._issued_entry_ids.add(entry.entry_id)

        self.entryAdded.emit(entry.entry_id, index)
        self.countChanged.emit(self.count)
        if was_empty:
            self.isEmptyChanged.emit(False)
        return entry

    def enqueue_many(
        self,
        items: Iterable[PlaybackItem],
    ) -> tuple[QueueEntry, ...]:
        validated = self._validate_items(items)
        if not validated:
            return ()
        entries = self._prepare_entries(validated)
        was_empty = self.is_empty
        first_index = self.count
        self._entries.extend(entries)
        self._issued_entry_ids.update(
            entry.entry_id for entry in entries
        )

        self.entriesAdded.emit(first_index, len(entries))
        self.countChanged.emit(self.count)
        if was_empty:
            self.isEmptyChanged.emit(False)
        return entries

    def insert(self, index: int, item: PlaybackItem) -> QueueEntry:
        self._require_index_type(index)
        if index < 0 or index > self.count:
            raise IndexError("index must be between 0 and count")
        entries = self._prepare_entries(self._validate_items((item,)))
        entry = entries[0]
        was_empty = self.is_empty
        old_current_index = self.current_index
        self._entries.insert(index, entry)
        self._issued_entry_ids.add(entry.entry_id)

        self.entryAdded.emit(entry.entry_id, index)
        self.countChanged.emit(self.count)
        if was_empty:
            self.isEmptyChanged.emit(False)
        new_current_index = self.current_index
        if new_current_index != old_current_index:
            self.currentIndexChanged.emit(new_current_index)
        return entry

    def remove(self, entry_id: str) -> bool:
        self._require_entry_id(entry_id)
        index = self._find_index(entry_id)
        if index < 0:
            self._logger.debug("Queue remove ignored for an unknown entry")
            return False

        old_count = self.count
        old_current_index = self.current_index
        removed_current = entry_id == self._current_entry_id
        self._entries.pop(index)
        if removed_current:
            self._current_entry_id = None

        self.entryRemoved.emit(entry_id, index)
        self.countChanged.emit(old_count - 1)
        if old_count == 1:
            self.isEmptyChanged.emit(True)
        if removed_current:
            self.currentEntryRemoved.emit(entry_id, old_current_index)
            self.currentEntryChanged.emit(None)
            self.currentIndexChanged.emit(-1)
        else:
            new_current_index = self.current_index
            if new_current_index != old_current_index:
                self.currentIndexChanged.emit(new_current_index)
        return True

    def remove_at(self, index: int) -> QueueEntry | None:
        self._require_index_type(index)
        if index < 0 or index >= self.count:
            return None
        entry = self._entries[index]
        self.remove(entry.entry_id)
        return entry

    def clear(self) -> bool:
        if self.is_empty:
            return False

        old_count = self.count
        old_current_id = self._current_entry_id
        old_current_index = self.current_index
        self._entries.clear()
        self._current_entry_id = None

        self._logger.info("Playback queue cleared")
        self.queueReset.emit()
        self.countChanged.emit(0)
        self.isEmptyChanged.emit(True)
        if old_current_id is not None:
            self.currentEntryRemoved.emit(
                old_current_id,
                old_current_index,
            )
            self.currentEntryChanged.emit(None)
            self.currentIndexChanged.emit(-1)
        return old_count > 0

    def replace_all(
        self,
        items: Iterable[PlaybackItem],
    ) -> tuple[QueueEntry, ...]:
        validated = self._validate_items(items)
        restored = tuple((item.track_ref, item) for item in validated)
        return self.restore(restored)

    def restore(
        self,
        values: Iterable[tuple[TrackRef, PlaybackItem | None]],
        *,
        current_index: int | None = None,
    ) -> tuple[QueueEntry, ...]:
        """Atomically rebuild identities and optionally restore the cursor."""

        restored = self._validate_restored_values(values)
        if current_index is not None:
            self._require_index_type(current_index, field="current_index")
            if current_index < 0 or current_index >= len(restored):
                raise IndexError("current_index must identify a restored entry")
        entries = self._prepare_restored_entries(restored)
        if not self._entries and not entries:
            return ()

        old_count = self.count
        was_empty = self.is_empty
        old_current_id = self._current_entry_id
        old_current_index = self.current_index
        self._entries = list(entries)
        self._issued_entry_ids.update(
            entry.entry_id for entry in entries
        )
        self._current_entry_id = (
            None if current_index is None else entries[current_index].entry_id
        )

        self._logger.info(
            "Playback queue replaced with %d entries",
            len(entries),
        )
        self.queueReset.emit()
        if len(entries) != old_count:
            self.countChanged.emit(len(entries))
        if was_empty != self.is_empty:
            self.isEmptyChanged.emit(self.is_empty)
        if old_current_id is not None:
            self.currentEntryRemoved.emit(
                old_current_id,
                old_current_index,
            )
        new_current = self.current_entry
        if old_current_id is not None or new_current is not None:
            self.currentEntryChanged.emit(new_current)
            self.currentIndexChanged.emit(self.current_index)
        return entries

    def set_current(self, entry_id: str) -> bool:
        self._require_entry_id(entry_id)
        index = self._find_index(entry_id)
        if index < 0:
            self._logger.debug(
                "Queue current selection ignored for an unknown entry"
            )
            return False
        if entry_id == self._current_entry_id:
            return True

        self._current_entry_id = entry_id
        self.currentEntryChanged.emit(self._entries[index])
        self.currentIndexChanged.emit(index)
        return True

    def set_current_index(self, index: int) -> bool:
        self._require_index_type(index)
        if index < 0 or index >= self.count:
            return False
        return self.set_current(self._entries[index].entry_id)

    def clear_current(self) -> bool:
        if self._current_entry_id is None:
            return False
        self._current_entry_id = None
        self.currentEntryChanged.emit(None)
        self.currentIndexChanged.emit(-1)
        return True

    def move(self, entry_id: str, target_index: int) -> bool:
        self._require_entry_id(entry_id)
        self._require_index_type(target_index, field="target_index")
        if target_index < 0 or target_index >= self.count:
            self._logger.debug(
                "Queue move ignored for an invalid target index"
            )
            return False
        source_index = self._find_index(entry_id)
        if source_index < 0:
            self._logger.debug("Queue move ignored for an unknown entry")
            return False
        if source_index == target_index:
            return True

        old_current_index = self.current_index
        entry = self._entries.pop(source_index)
        self._entries.insert(target_index, entry)

        self.entryMoved.emit(entry_id, source_index, target_index)
        new_current_index = self.current_index
        if new_current_index != old_current_index:
            self.currentIndexChanged.emit(new_current_index)
        return True

    def get_entry(self, entry_id: str) -> QueueEntry | None:
        self._require_entry_id(entry_id)
        index = self._find_index(entry_id)
        return None if index < 0 else self._entries[index]

    def index_of(self, entry_id: str) -> int:
        self._require_entry_id(entry_id)
        return self._find_index(entry_id)

    def snapshot(self) -> tuple[QueueEntry, ...]:
        return tuple(self._entries)

    @staticmethod
    def _validate_items(
        items: Iterable[PlaybackItem],
    ) -> tuple[PlaybackItem, ...]:
        try:
            validated = tuple(items)
        except TypeError as exc:
            raise TypeError(
                "items must be an iterable of PlaybackItem"
            ) from exc
        for item in validated:
            if not isinstance(item, PlaybackItem):
                raise TypeError("items must contain only PlaybackItem values")
        return validated

    def _prepare_entries(
        self,
        items: tuple[PlaybackItem, ...],
    ) -> tuple[QueueEntry, ...]:
        return self._prepare_restored_entries(
            tuple((item.track_ref, item) for item in items)
        )

    def _prepare_restored_entries(
        self,
        values: tuple[tuple[TrackRef, PlaybackItem | None], ...],
    ) -> tuple[QueueEntry, ...]:
        reserved: set[str] = set()
        entries: list[QueueEntry] = []
        for track_ref, item in values:
            entry_id = self._generate_entry_id(reserved)
            reserved.add(entry_id)
            entries.append(
                QueueEntry(
                    entry_id=entry_id,
                    item=item,
                    track_ref=track_ref,
                )
            )
        return tuple(entries)

    @staticmethod
    def _validate_restored_values(
        values: Iterable[tuple[TrackRef, PlaybackItem | None]],
    ) -> tuple[tuple[TrackRef, PlaybackItem | None], ...]:
        try:
            validated = tuple(values)
        except TypeError as exc:
            raise TypeError("values must be an iterable") from exc
        for value in validated:
            if not isinstance(value, tuple) or len(value) != 2:
                raise TypeError(
                    "values must contain (TrackRef, PlaybackItem | None) tuples"
                )
            track_ref, item = value
            if not isinstance(track_ref, TrackRef):
                raise TypeError("restored identities must be TrackRef values")
            if item is not None and not isinstance(item, PlaybackItem):
                raise TypeError(
                    "restored items must be PlaybackItem values or None"
                )
            if item is not None and item.track_ref != track_ref:
                raise ValueError(
                    "restored item and TrackRef must identify one track"
                )
        return validated

    def _generate_entry_id(self, reserved: set[str]) -> str:
        for attempt in range(1, _MAX_ID_GENERATION_ATTEMPTS + 1):
            try:
                entry_id = self._entry_id_factory()
            except Exception as exc:
                self._logger.warning("Queue entry ID generation failed")
                raise QueueIdGenerationError(
                    "queue entry ID generation failed"
                ) from exc
            if not isinstance(entry_id, str):
                self._logger.warning(
                    "Queue entry ID generator returned a non-string value"
                )
                raise QueueIdGenerationError(
                    "queue entry ID generator must return a string"
                )
            if not entry_id.strip():
                self._logger.warning(
                    "Queue entry ID generator returned an empty value"
                )
                raise QueueIdGenerationError(
                    "queue entry ID generator returned an empty value"
                )
            if (
                entry_id not in self._issued_entry_ids
                and entry_id not in reserved
            ):
                return entry_id
            self._logger.warning(
                "Queue entry ID collision on attempt %d of %d",
                attempt,
                _MAX_ID_GENERATION_ATTEMPTS,
            )
        raise QueueIdGenerationError(
            "could not generate a unique queue entry ID"
        )

    @staticmethod
    def _require_entry_id(entry_id: str) -> None:
        if not isinstance(entry_id, str):
            raise TypeError("entry_id must be a string")
        if not entry_id.strip():
            raise ValueError("entry_id must be non-empty")

    @staticmethod
    def _require_index_type(index: int, *, field: str = "index") -> None:
        if type(index) is not int:
            raise TypeError(f"{field} must be an integer")

    def _find_index(self, entry_id: str | None) -> int:
        if entry_id is None:
            return -1
        for index, entry in enumerate(self._entries):
            if entry.entry_id == entry_id:
                return index
        return -1
