from __future__ import annotations

import logging
import random
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal

from native.domain.media_identity import TrackRef
from native.domain.playback import (
    PlaybackError,
    PlaybackErrorCode,
    PlaybackItem,
    PlaybackMode,
    PlaybackState,
)
from native.domain.queue import QueueEntry
from native.services.playback import PlaybackService
from native.services.queue import QueueService

DEFAULT_PREVIOUS_RESTART_THRESHOLD_MS: Final = 3_000

_ASYNC_ADVANCE_ERRORS: Final = frozenset(
    {
        PlaybackErrorCode.ACCESS_DENIED,
        PlaybackErrorCode.FILE_UNAVAILABLE,
        PlaybackErrorCode.FORMAT_ERROR,
        PlaybackErrorCode.NETWORK_ERROR,
        PlaybackErrorCode.RESOURCE_ERROR,
        PlaybackErrorCode.UNKNOWN_ERROR,
    }
)


@dataclass(frozen=True, slots=True)
class _PlaybackSnapshot:
    item: PlaybackItem | None
    state: PlaybackState
    active_entry_id: str | None


class QueuePlaybackCoordinator(QObject):
    """Coordinate queue navigation around one QueueService and player."""

    playbackModeChanged = Signal(object)
    activeQueueEntryChanged = Signal(str)
    shuffleStateChanged = Signal()
    navigationAvailabilityChanged = Signal(bool, bool)
    entryPlaybackFailed = Signal(str, str)
    queueExhausted = Signal()
    queuePlaybackBlocked = Signal(str)

    def __init__(
        self,
        queue_service: QueueService,
        playback_service: PlaybackService,
        *,
        rng: random.Random | None = None,
        restart_threshold_ms: int = DEFAULT_PREVIOUS_RESTART_THRESHOLD_MS,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        application = QCoreApplication.instance()
        if application is None:
            raise RuntimeError(
                "QueuePlaybackCoordinator requires an existing Qt application"
            )
        current_thread = QThread.currentThread()
        if current_thread != application.thread():
            raise RuntimeError(
                "QueuePlaybackCoordinator must be created on the Qt "
                "application thread"
            )
        if not isinstance(queue_service, QueueService):
            raise TypeError("queue_service must be a QueueService")
        if not isinstance(playback_service, PlaybackService):
            raise TypeError("playback_service must be a PlaybackService")
        if queue_service.thread() != current_thread:
            raise RuntimeError(
                "QueueService must belong to the application thread"
            )
        if playback_service.thread() != current_thread:
            raise RuntimeError(
                "PlaybackService must belong to the application thread"
            )
        if parent is not None:
            if not isinstance(parent, QObject):
                raise TypeError("parent must be a QObject or None")
            if parent.thread() != current_thread:
                raise RuntimeError(
                    "QueuePlaybackCoordinator parent must belong to the "
                    "application thread"
                )
        if type(restart_threshold_ms) is not int or restart_threshold_ms < 0:
            raise ValueError(
                "restart_threshold_ms must be a non-negative integer"
            )
        active_rng = random.Random() if rng is None else rng
        if not callable(getattr(active_rng, "shuffle", None)):
            raise TypeError("rng must provide a callable shuffle method")

        super().__init__(parent)
        self._queue = queue_service
        self._playback = playback_service
        self._rng = active_rng
        self._restart_threshold_ms = restart_threshold_ms
        self._logger = logger or logging.getLogger(__name__)
        self._playback_mode = PlaybackMode.SEQUENTIAL
        self._shuffle_history: list[str] = []
        self._shuffle_history_cursor = -1
        self._shuffle_remaining: list[str] = []
        self._active_queue_entry_id: str | None = None
        self._active_media_generation: int | None = None
        self._passive_restored_entry_id: str | None = None
        self._operation_active = False
        self._changing_queue_current = False
        self._handled_end_key: tuple[int, str] | None = None
        self._handled_error_key: (
            tuple[int, str, PlaybackErrorCode] | None
        ) = None
        self._can_go_previous = False
        self._can_go_next = queue_service.count > 0
        self._connect_signals()

    @property
    def queue_service(self) -> QueueService:
        return self._queue

    @property
    def playback_service(self) -> PlaybackService:
        return self._playback

    @property
    def playback_mode(self) -> PlaybackMode:
        return self._playback_mode

    @property
    def restart_threshold_ms(self) -> int:
        return self._restart_threshold_ms

    @property
    def shuffle_history(self) -> tuple[str, ...]:
        return tuple(self._shuffle_history)

    @property
    def shuffle_history_cursor(self) -> int:
        return self._shuffle_history_cursor

    @property
    def shuffle_remaining(self) -> tuple[str, ...]:
        return tuple(self._shuffle_remaining)

    @property
    def active_queue_entry_id(self) -> str | None:
        return self._active_queue_entry_id

    @property
    def can_go_previous(self) -> bool:
        return self._compute_can_go_previous()

    @property
    def can_go_next(self) -> bool:
        return self._compute_can_go_next()

    def _connect_signals(self) -> None:
        self._queue.entryAdded.connect(self._on_entry_added)
        self._queue.entriesAdded.connect(self._on_entries_added)
        self._queue.entryRemoved.connect(self._on_entry_removed)
        self._queue.entryMoved.connect(self._on_entry_moved)
        self._queue.queueReset.connect(self._on_queue_reset)
        self._queue.currentEntryChanged.connect(
            self._on_queue_current_changed
        )
        self._queue.currentIndexChanged.connect(
            self._on_queue_current_index_changed
        )
        self._playback.currentItemChanged.connect(
            self._on_playback_item_changed
        )
        self._playback.positionChanged.connect(
            self._on_playback_position_changed
        )
        self._playback.errorChanged.connect(self._on_playback_error_changed)
        self._playback.mediaEnded.connect(self._on_media_ended)

    def set_playback_mode(self, mode: PlaybackMode | str) -> bool:
        try:
            normalized = (
                mode if isinstance(mode, PlaybackMode) else PlaybackMode(mode)
            )
        except (TypeError, ValueError):
            return False
        if normalized is self._playback_mode:
            return True

        self._playback_mode = normalized
        self._reset_shuffle_state(anchor_current=True)
        self.playbackModeChanged.emit(normalized)
        self._refresh_navigation_availability()
        return True

    def detach_from_queue(self) -> bool:
        """Keep the media playing while dropping all queue navigation state."""

        changed = (
            self._queue.current_entry_id is not None
            or self._active_queue_entry_id is not None
            or self._passive_restored_entry_id is not None
            or bool(self._shuffle_history)
            or bool(self._shuffle_remaining)
        )
        self._changing_queue_current = True
        try:
            self._queue.clear_current()
        finally:
            self._changing_queue_current = False
        self._set_active_queue_entry(None)
        self._passive_restored_entry_id = None
        self._reset_shuffle_state(anchor_current=False)
        self._refresh_navigation_availability()
        return changed

    def play_entry(self, entry_id: str) -> bool:
        try:
            entry = self._queue.get_entry(entry_id)
        except (TypeError, ValueError):
            return False
        if entry is None or not self._begin_operation():
            return False
        try:
            return self._play_entry_once(entry, history_action="explicit")
        finally:
            self._end_operation()

    def restore_queue(
        self,
        values: Iterable[tuple[TrackRef, PlaybackItem | None]],
        *,
        current_index: int | None,
    ) -> tuple[QueueEntry, ...]:
        """Rebuild a persisted queue without treating selection as playback."""

        self._changing_queue_current = True
        try:
            entries = self._queue.restore(
                values,
                current_index=current_index,
            )
        finally:
            self._changing_queue_current = False
        self._set_active_queue_entry(None)
        self._reset_shuffle_state(anchor_current=False)
        self._refresh_navigation_availability()
        return entries

    def restore_current_entry(self, entry_id: str) -> bool:
        """Load one restored queue entry without ever starting playback."""

        try:
            entry = self._queue.get_entry(entry_id)
        except (TypeError, ValueError):
            return False
        if entry is None or not self._begin_operation():
            return False
        try:
            self._changing_queue_current = True
            try:
                if not self._queue.set_current(entry.entry_id):
                    return False
            finally:
                self._changing_queue_current = False
            if entry.item is None:
                self._playback.clear()
                self._set_active_queue_entry(None)
                return False
            if not self._playback.load(entry.item):
                self._set_active_queue_entry(None)
                return False
            self._set_active_queue_entry(None)
            self._passive_restored_entry_id = entry.entry_id
            self._refresh_navigation_availability()
            return True
        finally:
            self._end_operation()

    def play_index(self, index: int) -> bool:
        if type(index) is not int or index < 0 or index >= self._queue.count:
            return False
        return self.play_entry(self._queue.entries[index].entry_id)

    def play_current(self) -> bool:
        entry = self._queue.current_entry
        if entry is None:
            return False
        return self.play_entry(entry.entry_id)

    def next(self) -> bool:
        if not self._begin_operation():
            return False
        try:
            return self._next_impl(
                attempted=set(),
                failure_trigger=False,
            )
        finally:
            self._end_operation()

    def previous(self) -> bool:
        if not self._begin_operation():
            return False
        try:
            return self._previous_impl()
        finally:
            self._end_operation()

    def _begin_operation(self) -> bool:
        if self._operation_active:
            self._logger.debug("Ignored re-entrant queue playback operation")
            return False
        self._operation_active = True
        return True

    def _end_operation(self) -> None:
        self._operation_active = False
        self._refresh_navigation_availability()

    def _play_entry_once(
        self,
        entry: QueueEntry,
        *,
        history_action: str,
    ) -> bool:
        if self._queue.get_entry(entry.entry_id) is not entry:
            return False
        if entry.item is None:
            self._emit_entry_failure(
                entry.entry_id,
                PlaybackErrorCode.FILE_UNAVAILABLE,
            )
            return False
        snapshot = _PlaybackSnapshot(
            item=self._playback.current_item,
            state=self._playback.playback_state,
            active_entry_id=self._active_queue_entry_id,
        )
        try:
            loaded = self._playback.load(entry.item)
        except Exception:
            self._logger.exception(
                "Unexpected queue media load failure entry=%r",
                entry.entry_id,
            )
            self._emit_entry_failure(
                entry.entry_id,
                PlaybackErrorCode.UNKNOWN_ERROR,
            )
            self._restore_playback_snapshot(snapshot)
            return False
        if not loaded:
            self._emit_entry_failure(
                entry.entry_id,
                self._playback.error_code,
            )
            self._restore_playback_snapshot(snapshot)
            return False

        self._changing_queue_current = True
        try:
            selected = self._queue.set_current(entry.entry_id)
        finally:
            self._changing_queue_current = False
        if not selected:
            self._playback.clear()
            self._restore_playback_snapshot(snapshot)
            return False

        self._set_active_queue_entry(
            entry.entry_id,
            media_generation=self._playback.media_generation,
        )
        try:
            started = self._playback.play()
        except Exception:
            self._logger.exception(
                "Unexpected queue media play failure entry=%r",
                entry.entry_id,
            )
            started = False
        if not started:
            self._emit_entry_failure(
                entry.entry_id,
                (
                    self._playback.error_code
                    if self._playback.has_error
                    else PlaybackErrorCode.UNKNOWN_ERROR
                ),
            )
            self._restore_playback_snapshot(snapshot)
            return False

        self._record_shuffle_success(entry.entry_id, history_action)
        self._refresh_navigation_availability()
        return True

    def _restore_playback_snapshot(
        self,
        snapshot: _PlaybackSnapshot,
    ) -> None:
        if self._playback.current_item == snapshot.item:
            return
        restored = snapshot.item is None
        if snapshot.item is None:
            self._playback.clear()
        else:
            try:
                restored = self._playback.load(snapshot.item)
                if restored and snapshot.state is PlaybackState.PLAYING:
                    restored = self._playback.play()
                elif restored and snapshot.state is PlaybackState.PAUSED:
                    restored = self._playback.play()
                    if restored:
                        restored = self._playback.pause()
            except Exception:
                self._logger.exception(
                    "Could not restore the previous playback item"
                )
                restored = False

        old_entry = (
            None
            if snapshot.active_entry_id is None
            else self._queue.get_entry(snapshot.active_entry_id)
        )
        self._changing_queue_current = True
        try:
            if restored and old_entry is not None:
                self._queue.set_current(old_entry.entry_id)
            else:
                self._queue.clear_current()
        finally:
            self._changing_queue_current = False
        if restored and old_entry is not None:
            self._set_active_queue_entry(
                old_entry.entry_id,
                media_generation=self._playback.media_generation,
            )
        else:
            self._set_active_queue_entry(None)

    def _next_impl(
        self,
        *,
        attempted: set[str],
        failure_trigger: bool,
    ) -> bool:
        if self._playback_mode is PlaybackMode.SHUFFLE:
            return self._shuffle_next(
                attempted=attempted,
                failure_trigger=failure_trigger,
            )
        return self._sequential_next(
            attempted=attempted,
            failure_trigger=failure_trigger,
        )

    def _sequential_next(
        self,
        *,
        attempted: set[str],
        failure_trigger: bool,
    ) -> bool:
        start = (
            0
            if self._queue.current_index < 0
            else self._queue.current_index + 1
        )
        candidates = tuple(self._queue.entries[start:])
        if not candidates:
            if failure_trigger:
                self.queuePlaybackBlocked.emit("next")
            else:
                self.queueExhausted.emit()
            return False

        attempted_any = False
        for entry in candidates:
            if (
                entry.entry_id in attempted
                or len(attempted) >= self._queue.count
            ):
                continue
            attempted.add(entry.entry_id)
            attempted_any = True
            if self._play_entry_once(entry, history_action="new"):
                return True
        if attempted_any or failure_trigger:
            self.queuePlaybackBlocked.emit("next")
        else:
            self.queueExhausted.emit()
        return False

    def _previous_impl(self) -> bool:
        entry = self._navigation_entry()
        if entry is None:
            return False
        if self._playback.position > self._restart_threshold_ms:
            return self._restart_active_entry(entry)
        if self._playback_mode is PlaybackMode.SHUFFLE:
            return self._shuffle_previous(entry)

        candidates = tuple(
            reversed(self._queue.entries[: self._queue.current_index])
        )
        if not candidates:
            return self._restart_active_entry(entry)
        attempted: set[str] = set()
        for candidate in candidates:
            if len(attempted) >= self._queue.count:
                break
            attempted.add(candidate.entry_id)
            if self._play_entry_once(candidate, history_action="new"):
                return True
        self.queuePlaybackBlocked.emit("previous")
        return False

    def _restart_active_entry(self, entry: QueueEntry) -> bool:
        try:
            if self._playback.seek(0) and self._playback.play():
                self._set_active_queue_entry(
                    entry.entry_id,
                    media_generation=self._playback.media_generation,
                )
                self._refresh_navigation_availability()
                return True
        except Exception:
            self._logger.exception(
                "Could not seek the active queue entry to its start"
            )
        return self._play_entry_once(entry, history_action="preserve")

    def _shuffle_previous(self, active_entry: QueueEntry) -> bool:
        self._ensure_shuffle_anchor(active_entry.entry_id)
        if self._shuffle_history_cursor <= 0:
            return self._restart_active_entry(active_entry)

        attempted: set[str] = set()
        for history_index in range(
            self._shuffle_history_cursor - 1,
            -1,
            -1,
        ):
            entry_id = self._shuffle_history[history_index]
            if entry_id in attempted:
                continue
            entry = self._queue.get_entry(entry_id)
            if entry is None:
                continue
            attempted.add(entry_id)
            if self._play_entry_once(entry, history_action="preserve"):
                self._shuffle_history_cursor = history_index
                self.shuffleStateChanged.emit()
                self._refresh_navigation_availability()
                return True
            if len(attempted) >= self._queue.count:
                break
        self.queuePlaybackBlocked.emit("previous")
        return False

    def _shuffle_next(
        self,
        *,
        attempted: set[str],
        failure_trigger: bool,
    ) -> bool:
        active = self._active_entry()
        if active is not None:
            self._ensure_shuffle_anchor(active.entry_id)
        for history_index in range(
            self._shuffle_history_cursor + 1,
            len(self._shuffle_history),
        ):
            entry_id = self._shuffle_history[history_index]
            if entry_id in attempted:
                continue
            entry = self._queue.get_entry(entry_id)
            if entry is None:
                continue
            attempted.add(entry_id)
            if self._play_entry_once(entry, history_action="preserve"):
                self._shuffle_history_cursor = history_index
                self.shuffleStateChanged.emit()
                return True
            if len(attempted) >= self._queue.count:
                break

        while len(attempted) < self._queue.count:
            entry_id = self._take_shuffle_candidate(attempted)
            if entry_id is None:
                break
            attempted.add(entry_id)
            entry = self._queue.get_entry(entry_id)
            if entry is None:
                continue
            if self._play_entry_once(entry, history_action="new"):
                return True

        if attempted or failure_trigger:
            self.queuePlaybackBlocked.emit("next")
        elif self._queue.is_empty:
            self.queueExhausted.emit()
        return False

    def _take_shuffle_candidate(
        self,
        attempted: set[str],
    ) -> str | None:
        for rebuild in range(2):
            if not self._shuffle_remaining:
                self._build_shuffle_remaining()
            while self._shuffle_remaining:
                entry_id = self._shuffle_remaining.pop()
                self.shuffleStateChanged.emit()
                if (
                    entry_id not in attempted
                    and self._queue.get_entry(entry_id) is not None
                ):
                    return entry_id
            if rebuild == 1:
                break
        return None

    def _build_shuffle_remaining(self) -> None:
        ids = [entry.entry_id for entry in self._queue.entries]
        current_id = self._queue.current_entry_id
        if len(ids) > 1 and current_id is not None:
            ids = [entry_id for entry_id in ids if entry_id != current_id]
        self._rng.shuffle(ids)
        self._shuffle_remaining = ids
        self.shuffleStateChanged.emit()

    def _ensure_shuffle_anchor(self, entry_id: str) -> None:
        if (
            0 <= self._shuffle_history_cursor < len(self._shuffle_history)
            and self._shuffle_history[self._shuffle_history_cursor] == entry_id
        ):
            return
        self._shuffle_history = [entry_id]
        self._shuffle_history_cursor = 0
        self._build_shuffle_remaining()
        self.shuffleStateChanged.emit()

    def _record_shuffle_success(
        self,
        entry_id: str,
        action: str,
    ) -> None:
        if self._playback_mode is not PlaybackMode.SHUFFLE:
            return
        self._shuffle_remaining = [
            candidate
            for candidate in self._shuffle_remaining
            if candidate != entry_id
        ]
        if action == "preserve":
            self.shuffleStateChanged.emit()
            return
        if (
            0 <= self._shuffle_history_cursor < len(self._shuffle_history)
            and self._shuffle_history[self._shuffle_history_cursor] == entry_id
        ):
            self.shuffleStateChanged.emit()
            return
        if self._shuffle_history_cursor + 1 < len(self._shuffle_history):
            del self._shuffle_history[self._shuffle_history_cursor + 1 :]
        self._shuffle_history.append(entry_id)
        self._shuffle_history_cursor = len(self._shuffle_history) - 1
        self.shuffleStateChanged.emit()

    def _reset_shuffle_state(self, *, anchor_current: bool) -> None:
        old_state = (
            tuple(self._shuffle_history),
            self._shuffle_history_cursor,
            tuple(self._shuffle_remaining),
        )
        self._shuffle_history = []
        self._shuffle_history_cursor = -1
        self._shuffle_remaining = []
        if (
            anchor_current
            and self._playback_mode is PlaybackMode.SHUFFLE
            and self._active_entry() is not None
        ):
            assert self._active_queue_entry_id is not None
            self._shuffle_history = [self._active_queue_entry_id]
            self._shuffle_history_cursor = 0
            self._build_shuffle_remaining()
        new_state = (
            tuple(self._shuffle_history),
            self._shuffle_history_cursor,
            tuple(self._shuffle_remaining),
        )
        if new_state != old_state:
            self.shuffleStateChanged.emit()

    def _prune_shuffle_entry(self, entry_id: str) -> None:
        old_history = tuple(self._shuffle_history)
        old_remaining = tuple(self._shuffle_remaining)
        prefix = self._shuffle_history[: self._shuffle_history_cursor + 1]
        self._shuffle_history = [
            candidate
            for candidate in self._shuffle_history
            if candidate != entry_id
        ]
        kept_prefix = [
            candidate for candidate in prefix if candidate != entry_id
        ]
        self._shuffle_history_cursor = len(kept_prefix) - 1
        self._shuffle_remaining = [
            candidate
            for candidate in self._shuffle_remaining
            if candidate != entry_id
        ]
        if (
            old_history != tuple(self._shuffle_history)
            or old_remaining != tuple(self._shuffle_remaining)
        ):
            self.shuffleStateChanged.emit()

    def _active_entry(self) -> QueueEntry | None:
        entry_id = self._active_queue_entry_id
        if (
            entry_id is None
            or self._queue.current_entry_id != entry_id
        ):
            return None
        entry = self._queue.get_entry(entry_id)
        current_item = self._playback.current_item
        if (
            entry is None
            or current_item is None
            or current_item.track_ref != entry.track_ref
        ):
            return None
        return entry

    def _navigation_entry(self) -> QueueEntry | None:
        active = self._active_entry()
        if active is not None:
            return active
        entry_id = self._passive_restored_entry_id
        if entry_id is not None and self._queue.current_entry_id == entry_id:
            entry = self._queue.get_entry(entry_id)
            current_item = self._playback.current_item
            if (
                entry is not None
                and current_item is not None
                and current_item.track_ref == entry.track_ref
            ):
                return entry
        current = self._queue.current_entry
        if current is not None and current.item is None:
            return current
        return None

    def _set_active_queue_entry(
        self,
        entry_id: str | None,
        *,
        media_generation: int | None = None,
    ) -> None:
        old_id = self._active_queue_entry_id
        self._active_queue_entry_id = entry_id
        self._passive_restored_entry_id = None
        self._active_media_generation = (
            None if entry_id is None else media_generation
        )
        self._handled_error_key = None
        if old_id != entry_id:
            self.activeQueueEntryChanged.emit(entry_id or "")

    def _emit_entry_failure(
        self,
        entry_id: str,
        error_code: PlaybackErrorCode,
    ) -> None:
        self._logger.warning(
            "Queue entry playback failed entry=%r code=%s",
            entry_id,
            error_code.value,
        )
        self.entryPlaybackFailed.emit(entry_id, error_code.value)

    def _on_entry_added(self, entry_id: str, unused_index: int) -> None:
        if (
            self._playback_mode is PlaybackMode.SHUFFLE
            and entry_id != self._active_queue_entry_id
            and entry_id not in self._shuffle_remaining
        ):
            self._shuffle_remaining.append(entry_id)
            self._rng.shuffle(self._shuffle_remaining)
            self.shuffleStateChanged.emit()
        self._refresh_navigation_availability()

    def _on_entries_added(self, first_index: int, count: int) -> None:
        if self._playback_mode is PlaybackMode.SHUFFLE:
            changed = False
            for entry in self._queue.entries[first_index : first_index + count]:
                if (
                    entry.entry_id != self._active_queue_entry_id
                    and entry.entry_id not in self._shuffle_remaining
                ):
                    self._shuffle_remaining.append(entry.entry_id)
                    changed = True
            if changed:
                self._rng.shuffle(self._shuffle_remaining)
                self.shuffleStateChanged.emit()
        self._refresh_navigation_availability()

    def _on_entry_removed(
        self,
        entry_id: str,
        unused_index: int,
    ) -> None:
        self._prune_shuffle_entry(entry_id)
        if entry_id in {
            self._active_queue_entry_id,
            self._passive_restored_entry_id,
        }:
            self._stop_and_clear_active_playback()
            self._reset_shuffle_state(anchor_current=False)
        self._refresh_navigation_availability()

    def _on_entry_moved(
        self,
        unused_entry_id: str,
        unused_source: int,
        unused_target: int,
    ) -> None:
        self._refresh_navigation_availability()

    def _on_queue_reset(self) -> None:
        if (
            self._active_queue_entry_id is not None
            or self._passive_restored_entry_id is not None
        ):
            self._stop_and_clear_active_playback()
        self._reset_shuffle_state(anchor_current=False)
        self._refresh_navigation_availability()

    def _stop_and_clear_active_playback(self) -> None:
        was_active = self._operation_active
        self._operation_active = True
        try:
            self._set_active_queue_entry(None)
            self._passive_restored_entry_id = None
            try:
                self._playback.stop()
            finally:
                self._playback.clear()
        except Exception:
            self._logger.exception(
                "Could not clear playback after queue current removal"
            )
        finally:
            self._operation_active = was_active

    def _on_queue_current_changed(self, unused_entry: object) -> None:
        if self._changing_queue_current:
            self._refresh_navigation_availability()
            return
        if (
            self._passive_restored_entry_id is not None
            and self._queue.current_entry_id
            != self._passive_restored_entry_id
        ):
            self._passive_restored_entry_id = None
            self._reset_shuffle_state(anchor_current=False)
        if self._queue.current_entry_id != self._active_queue_entry_id:
            self._set_active_queue_entry(None)
            self._reset_shuffle_state(anchor_current=False)
            if self._queue.current_entry_id is not None:
                self._changing_queue_current = True
                try:
                    self._queue.clear_current()
                finally:
                    self._changing_queue_current = False
        self._refresh_navigation_availability()

    def _on_queue_current_index_changed(self, unused_index: int) -> None:
        self._refresh_navigation_availability()

    def _on_playback_item_changed(self, unused_item: object) -> None:
        if self._operation_active:
            return
        if self._passive_restored_entry_id is not None:
            entry = self._queue.get_entry(self._passive_restored_entry_id)
            item = self._playback.current_item
            if (
                entry is None
                or item is None
                or item.track_ref != entry.track_ref
            ):
                self.detach_from_queue()
            return
        if self._active_entry() is None and self._active_queue_entry_id:
            self.detach_from_queue()

    def _on_playback_position_changed(self, position: int) -> None:
        if (
            position > 0
            and self._handled_end_key is not None
            and self._active_media_generation is not None
            and self._handled_end_key
            == (
                self._active_media_generation,
                self._active_queue_entry_id or "",
            )
        ):
            self._handled_end_key = None
        self._refresh_navigation_availability()

    def _on_media_ended(self, item: PlaybackItem) -> None:
        entry = self._active_entry()
        if (
            self._operation_active
            or entry is None
            or not isinstance(item, PlaybackItem)
            or item.track_ref != entry.track_ref
            or self._active_media_generation
            != self._playback.media_generation
        ):
            return
        end_key = (
            self._playback.media_generation,
            entry.entry_id,
        )
        if self._handled_end_key == end_key:
            return
        self._handled_end_key = end_key
        if not self._begin_operation():
            return
        try:
            if self._playback_mode is PlaybackMode.REPEAT_ONE:
                if not self._restart_active_entry(entry):
                    self.queuePlaybackBlocked.emit("repeat_one")
            else:
                self._next_impl(
                    attempted=set(),
                    failure_trigger=False,
                )
        finally:
            self._end_operation()

    def _on_playback_error_changed(self, error: object) -> None:
        if (
            self._operation_active
            or not isinstance(error, PlaybackError)
            or error.code not in _ASYNC_ADVANCE_ERRORS
        ):
            return
        entry = self._active_entry()
        if (
            entry is None
            or self._active_media_generation
            != self._playback.media_generation
        ):
            return
        error_key = (
            self._playback.media_generation,
            entry.entry_id,
            error.code,
        )
        if self._handled_error_key == error_key:
            return
        self._handled_error_key = error_key
        self._emit_entry_failure(entry.entry_id, error.code)
        if not self._begin_operation():
            return
        try:
            self._next_impl(
                attempted={entry.entry_id},
                failure_trigger=True,
            )
        finally:
            self._end_operation()

    def _compute_can_go_previous(self) -> bool:
        entry = self._navigation_entry()
        if entry is None:
            return False
        if self._playback.position > self._restart_threshold_ms:
            return True
        if self._playback_mode is PlaybackMode.SHUFFLE:
            return self._shuffle_history_cursor > 0
        return self._queue.current_index > 0

    def _compute_can_go_next(self) -> bool:
        if self._queue.is_empty:
            return False
        if self._queue.current_entry_id is None:
            return True
        current = self._queue.current_entry
        if current is not None and current.item is None:
            if self._playback_mode is PlaybackMode.SHUFFLE:
                return self._queue.count > 1
            return self._queue.current_index < self._queue.count - 1
        if (
            current is not None
            and current.entry_id == self._passive_restored_entry_id
            and self._playback.current_item is not None
            and self._playback.current_item.track_ref == current.track_ref
        ):
            if self._playback_mode is PlaybackMode.SHUFFLE:
                return True
            return self._queue.current_index < self._queue.count - 1
        if self._active_entry() is None:
            return False
        if self._playback_mode is PlaybackMode.SHUFFLE:
            return True
        return self._queue.current_index < self._queue.count - 1

    def _refresh_navigation_availability(self) -> None:
        can_previous = self._compute_can_go_previous()
        can_next = self._compute_can_go_next()
        if (
            can_previous == self._can_go_previous
            and can_next == self._can_go_next
        ):
            return
        self._can_go_previous = can_previous
        self._can_go_next = can_next
        self.navigationAvailabilityChanged.emit(
            can_previous,
            can_next,
        )
