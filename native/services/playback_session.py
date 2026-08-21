from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from enum import Enum
from typing import Final

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot

from native.core.errors import UserStateError, UserStateSchemaError
from native.domain.media_identity import TrackRef
from native.domain.playback import PlaybackItem, PlaybackState
from native.domain.user_state import PlaybackSessionSnapshot
from native.repositories.user_state import UserStateRepository, format_utc_timestamp
from native.services.playback import PlaybackService
from native.services.playback_items import (
    PlaybackItemAdapterError,
    PlaybackItemFactory,
)
from native.services.queue import QueueService
from native.services.queue_playback import QueuePlaybackCoordinator

SESSION_SAVE_DEBOUNCE_MS: Final = 350
POSITION_CHECKPOINT_INTERVAL_MS: Final = 5_000
POSITION_RESTORE_TIMEOUT_MS: Final = 5_000

UtcClock = Callable[[], datetime]
TimerFactory = Callable[[QObject], QObject]


class PlaybackSessionRestoreState(str, Enum):
    NOT_RESTORED = "not_restored"
    RESTORING = "restoring"
    RESTORED = "restored"
    FAILED = "failed"


class _TransientPlaybackSessionStateError(ValueError):
    """A synchronous queue/media transition is not ready to snapshot yet."""


class PlaybackSessionService(QObject):
    """Persist and safely restore one primary process playback session."""

    restoreStateChanged = Signal(object)
    stateError = Signal(str, str)

    def __init__(
        self,
        repository: UserStateRepository,
        queue_service: QueueService,
        playback_service: PlaybackService,
        coordinator: QueuePlaybackCoordinator,
        item_factory: PlaybackItemFactory,
        *,
        utc_clock: UtcClock | None = None,
        timer_factory: TimerFactory | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        application = QCoreApplication.instance()
        if application is None or QThread.currentThread() != application.thread():
            raise RuntimeError(
                "PlaybackSessionService must be created on the Qt "
                "application thread"
            )
        if not isinstance(repository, UserStateRepository):
            raise TypeError("repository must be UserStateRepository")
        if not repository.initialized:
            raise UserStateSchemaError(
                "The user-state repository must be initialized explicitly."
            )
        if not isinstance(queue_service, QueueService):
            raise TypeError("queue_service must be QueueService")
        if not isinstance(playback_service, PlaybackService):
            raise TypeError("playback_service must be PlaybackService")
        if not isinstance(coordinator, QueuePlaybackCoordinator):
            raise TypeError("coordinator must be QueuePlaybackCoordinator")
        if coordinator.queue_service is not queue_service:
            raise ValueError("coordinator must use the supplied QueueService")
        if coordinator.playback_service is not playback_service:
            raise ValueError("coordinator must use the supplied PlaybackService")
        if not isinstance(item_factory, PlaybackItemFactory):
            raise TypeError("item_factory must be PlaybackItemFactory")
        if utc_clock is not None and not callable(utc_clock):
            raise TypeError("utc_clock must be callable or None")
        if timer_factory is not None and not callable(timer_factory):
            raise TypeError("timer_factory must be callable or None")

        super().__init__(parent)
        self._repository = repository
        self._queue = queue_service
        self._playback = playback_service
        self._coordinator = coordinator
        self._item_factory = item_factory
        self._utc_clock = utc_clock or (lambda: datetime.now(UTC))
        self._logger = logger or logging.getLogger(__name__)
        self._restore_state = PlaybackSessionRestoreState.NOT_RESTORED
        self._saving_enabled = False
        self._unavailable_current_ref: TrackRef | None = None
        self._unavailable_queue_entry_id: str | None = None
        self._unavailable_position_ms = 0
        self._pending_restore_position: tuple[int, TrackRef, int] | None = None

        active_timer_factory = timer_factory or QTimer
        self._debounce_timer = self._make_timer(
            active_timer_factory,
            single_shot=True,
            interval_ms=SESSION_SAVE_DEBOUNCE_MS,
        )
        self._checkpoint_timer = self._make_timer(
            active_timer_factory,
            single_shot=False,
            interval_ms=POSITION_CHECKPOINT_INTERVAL_MS,
        )
        self._restore_timer = self._make_timer(
            active_timer_factory,
            single_shot=True,
            interval_ms=POSITION_RESTORE_TIMEOUT_MS,
        )
        self._debounce_timer.timeout.connect(self._on_debounce_timeout)
        self._checkpoint_timer.timeout.connect(self._on_checkpoint_timeout)
        self._restore_timer.timeout.connect(self._on_restore_timeout)
        self._connect_signals()

    @property
    def repository(self) -> UserStateRepository:
        return self._repository

    @property
    def queue_service(self) -> QueueService:
        return self._queue

    @property
    def playback_service(self) -> PlaybackService:
        return self._playback

    @property
    def coordinator(self) -> QueuePlaybackCoordinator:
        return self._coordinator

    @property
    def restore_state(self) -> PlaybackSessionRestoreState:
        return self._restore_state

    @property
    def saving_enabled(self) -> bool:
        return self._saving_enabled

    def _make_timer(
        self,
        factory: TimerFactory,
        *,
        single_shot: bool,
        interval_ms: int,
    ) -> QObject:
        timer = factory(self)
        required = (
            "isActive",
            "setInterval",
            "setSingleShot",
            "start",
            "stop",
            "timeout",
        )
        if not isinstance(timer, QObject) or any(
            not hasattr(timer, member) for member in required
        ):
            raise TypeError("timer_factory must return a QTimer-compatible QObject")
        timer.setSingleShot(single_shot)
        timer.setInterval(interval_ms)
        return timer

    def _connect_signals(self) -> None:
        self._queue.entryAdded.connect(self._schedule_save)
        self._queue.entriesAdded.connect(self._schedule_save)
        self._queue.entryRemoved.connect(self._schedule_save)
        self._queue.entryMoved.connect(self._schedule_save)
        self._queue.queueReset.connect(self._schedule_save)
        self._queue.currentIndexChanged.connect(self._schedule_save)
        self._queue.currentEntryChanged.connect(
            self._on_queue_current_entry_changed
        )
        self._coordinator.playbackModeChanged.connect(self._schedule_save)
        self._playback.volumeChanged.connect(self._schedule_save)
        self._playback.mutedChanged.connect(self._schedule_save)
        self._playback.currentItemAboutToChange.connect(
            self._on_current_item_about_to_change
        )
        self._playback.currentItemChanged.connect(self._on_current_item_changed)
        self._playback.playbackStateChanged.connect(
            self._on_playback_state_changed
        )
        self._playback.durationChanged.connect(self._on_restore_media_ready)
        self._playback.seekableChanged.connect(self._on_restore_media_ready)
        self._playback.seekCompleted.connect(self._on_seek_completed)
        self._playback.stopCompleted.connect(self._on_stop_completed)
        self._playback.mediaEnded.connect(self._on_media_ended)

    def restore(self) -> bool:
        """Restore once, retaining stopped playback and never calling play()."""

        if self._restore_state is not PlaybackSessionRestoreState.NOT_RESTORED:
            return False
        self._set_restore_state(PlaybackSessionRestoreState.RESTORING)
        try:
            snapshot = self._repository.load_playback_session()
        except Exception as exc:
            self._fail_restore(exc)
            return False
        if snapshot is None:
            self._finish_restore()
            return True

        try:
            self._playback.set_volume(snapshot.volume)
            self._playback.set_muted(snapshot.muted)
            if not self._coordinator.set_playback_mode(snapshot.playback_mode):
                raise ValueError("stored playback mode could not be restored")
            restored_values = tuple(
                (track_ref, self._resolve_optional(track_ref))
                for track_ref in snapshot.queue_track_refs
            )
            entries = self._coordinator.restore_queue(
                restored_values,
                current_index=snapshot.current_queue_position,
            )
        except Exception as exc:
            self._fail_restore(exc)
            return False

        current_ref = snapshot.current_track_ref
        if current_ref is None:
            self._playback.clear()
            self._finish_restore()
            return True

        loaded = False
        restored_queue_entry_id: str | None = None
        if snapshot.current_queue_position is not None:
            entry = entries[snapshot.current_queue_position]
            restored_queue_entry_id = entry.entry_id
            if entry.item is None:
                self._unavailable_current_ref = current_ref
                self._unavailable_queue_entry_id = entry.entry_id
                self._unavailable_position_ms = snapshot.position_ms
                self._playback.clear()
                self._report_nonfatal(
                    "PlaybackSessionMediaUnavailable",
                    "The restored current queue item is temporarily unavailable.",
                )
            else:
                loaded = self._coordinator.restore_current_entry(entry.entry_id)
        else:
            item = self._resolve_optional(current_ref)
            if item is None:
                self._unavailable_current_ref = current_ref
                self._unavailable_position_ms = snapshot.position_ms
                self._playback.clear()
                self._report_nonfatal(
                    "PlaybackSessionMediaUnavailable",
                    "The restored current media is temporarily unavailable.",
                )
            else:
                loaded = self._playback.load(item)

        if not loaded:
            if self._unavailable_current_ref is None:
                self._unavailable_current_ref = current_ref
                self._unavailable_queue_entry_id = restored_queue_entry_id
                self._unavailable_position_ms = snapshot.position_ms
                self._report_nonfatal(
                    "PlaybackSessionMediaLoadError",
                    "The restored current media could not be loaded.",
                )
            self._finish_restore()
            return True
        if snapshot.position_ms == 0:
            self._finish_restore()
            return True

        self._pending_restore_position = (
            self._playback.media_generation,
            current_ref,
            snapshot.position_ms,
        )
        self._restore_timer.start()
        self._try_restore_position()
        return True

    def _resolve_optional(self, track_ref: TrackRef) -> PlaybackItem | None:
        try:
            return self._item_factory.from_track_ref(track_ref)
        except PlaybackItemAdapterError:
            self._logger.info(
                "Playback session TrackRef is currently unavailable: %s",
                track_ref.canonical_key,
            )
            return None

    def build_snapshot(
        self,
        *,
        current_item_override: PlaybackItem | None = None,
        position_override: int | None = None,
    ) -> PlaybackSessionSnapshot:
        """Build a durable identity-only view of the current runtime session."""

        persistent_refs: list[TrackRef] = []
        mapped_current: int | None = None
        current_entry_id = self._queue.current_entry_id
        for entry in self._queue.entries:
            if not entry.track_ref.is_persistent:
                continue
            if entry.entry_id == current_entry_id:
                mapped_current = len(persistent_refs)
            persistent_refs.append(entry.track_ref)

        active_item = current_item_override or self._playback.current_item
        current_ref = (
            None if active_item is None else active_item.track_ref
        )
        using_unavailable_current = False
        if current_ref is None:
            current_ref = self._unavailable_current_ref
            using_unavailable_current = current_ref is not None
        if current_ref is not None and not current_ref.is_persistent:
            current_ref = None
            mapped_current = None
        if mapped_current is not None:
            expected_ref = persistent_refs[mapped_current]
            if current_ref is None:
                entry = self._queue.current_entry
                if entry is not None and entry.item is None:
                    current_ref = expected_ref
            if current_ref != expected_ref:
                raise _TransientPlaybackSessionStateError(
                    "runtime queue current and playback media are inconsistent"
                )
        if position_override is not None:
            position_ms = position_override
        elif using_unavailable_current:
            position_ms = self._unavailable_position_ms
        else:
            position_ms = self._playback.position
        if current_ref is None:
            position_ms = 0
        return PlaybackSessionSnapshot(
            playback_mode=self._coordinator.playback_mode,
            volume=self._playback.volume,
            muted=self._playback.muted,
            queue_track_refs=tuple(persistent_refs),
            current_queue_position=mapped_current,
            current_track_ref=current_ref,
            position_ms=max(0, int(position_ms)),
            updated_at_utc=format_utc_timestamp(self._utc_clock()),
        )

    @Slot(result=bool)
    def flush(self) -> bool:
        """Synchronously save the final primary-process snapshot."""

        self._debounce_timer.stop()
        self._checkpoint_timer.stop()
        if not self._saving_enabled:
            return False
        return self._save_current_snapshot(operation="flush")

    @Slot()
    def _on_debounce_timeout(self) -> None:
        self._save_current_snapshot(operation="debounced_save")

    @Slot()
    def _on_checkpoint_timeout(self) -> None:
        if self._playback.playback_state is PlaybackState.PLAYING:
            self._save_current_snapshot(operation="position_checkpoint")

    @Slot()
    def _on_restore_timeout(self) -> None:
        if self._pending_restore_position is None:
            return
        self._pending_restore_position = None
        self._report_nonfatal(
            "PlaybackSessionPositionRestoreError",
            "The saved playback position could not be restored.",
        )
        self._finish_restore()

    @Slot(object, int, int)
    def _on_current_item_about_to_change(
        self,
        item: object,
        position_ms: int,
        media_generation: int,
    ) -> None:
        if (
            not self._saving_enabled
            or not isinstance(item, PlaybackItem)
            or media_generation != self._playback.media_generation
        ):
            return
        self._save_current_snapshot(
            operation="media_change_checkpoint",
            current_item_override=item,
            position_override=max(0, int(position_ms)),
        )

    @Slot(object)
    def _on_current_item_changed(self, unused_item: object) -> None:
        if self._restore_state is not PlaybackSessionRestoreState.RESTORING:
            self._unavailable_current_ref = None
            self._unavailable_queue_entry_id = None
            self._unavailable_position_ms = 0
        self._schedule_save()

    @Slot(object)
    def _on_queue_current_entry_changed(self, unused_entry: object) -> None:
        if (
            self._restore_state is not PlaybackSessionRestoreState.RESTORING
            and self._unavailable_queue_entry_id is not None
            and self._queue.current_entry_id
            != self._unavailable_queue_entry_id
        ):
            self._unavailable_current_ref = None
            self._unavailable_queue_entry_id = None
            self._unavailable_position_ms = 0
        self._schedule_save()

    @Slot(object)
    def _on_playback_state_changed(self, state: object) -> None:
        if state is PlaybackState.PLAYING:
            if self._saving_enabled and not self._checkpoint_timer.isActive():
                self._checkpoint_timer.start()
            return
        self._checkpoint_timer.stop()
        if state is PlaybackState.PAUSED:
            self._save_current_snapshot(operation="pause_checkpoint")

    @Slot(object)
    def _on_restore_media_ready(self, unused_value: object) -> None:
        self._try_restore_position()

    @Slot(int, int)
    def _on_seek_completed(
        self,
        media_generation: int,
        unused_position: int,
    ) -> None:
        if self._restore_state is PlaybackSessionRestoreState.RESTORING:
            return
        if media_generation == self._playback.media_generation:
            self._save_current_snapshot(operation="seek_checkpoint")

    @Slot(int, int)
    def _on_stop_completed(
        self,
        media_generation: int,
        unused_position: int,
    ) -> None:
        if media_generation == self._playback.media_generation:
            self._save_current_snapshot(operation="stop_checkpoint")

    @Slot(object)
    def _on_media_ended(self, unused_item: object) -> None:
        self._save_current_snapshot(operation="end_of_media_checkpoint")

    @Slot()
    def _schedule_save(self, *unused: object) -> None:
        if self._saving_enabled:
            self._debounce_timer.start()

    def _save_current_snapshot(
        self,
        *,
        operation: str,
        current_item_override: PlaybackItem | None = None,
        position_override: int | None = None,
    ) -> bool:
        if not self._saving_enabled:
            return False
        try:
            snapshot = self.build_snapshot(
                current_item_override=current_item_override,
                position_override=position_override,
            )
            self._repository.save_playback_session(snapshot)
            return True
        except _TransientPlaybackSessionStateError as exc:
            if operation not in {
                "debounced_save",
                "flush",
                "position_checkpoint",
            }:
                self._logger.debug(
                    "Deferred playback session %s during queue/media transition",
                    operation,
                )
                self._schedule_save()
                return False
            self._logger.error(
                "Playback session %s found inconsistent runtime state",
                operation,
            )
            self.stateError.emit(
                type(exc).__name__,
                "The playback session could not be saved.",
            )
            return False
        except Exception as exc:
            self._logger.exception(
                "Playback session %s failed",
                operation,
                exc_info=exc,
            )
            code = (
                type(exc).__name__
                if isinstance(exc, (UserStateError, TypeError, ValueError))
                else "PlaybackSessionSaveError"
            )
            self.stateError.emit(
                code,
                "The playback session could not be saved.",
            )
            return False

    def _try_restore_position(self) -> None:
        pending = self._pending_restore_position
        if pending is None:
            return
        generation, track_ref, saved_position = pending
        item = self._playback.current_item
        if (
            generation != self._playback.media_generation
            or item is None
            or item.track_ref != track_ref
        ):
            self._pending_restore_position = None
            self._report_nonfatal(
                "PlaybackSessionPositionRestoreError",
                "The current media changed before its position was restored.",
            )
            self._finish_restore()
            return
        if not self._playback.seekable or self._playback.duration <= 0:
            return
        target = min(saved_position, self._playback.duration)
        self._pending_restore_position = None
        if not self._playback.seek(target):
            self._report_nonfatal(
                "PlaybackSessionPositionRestoreError",
                "The saved playback position could not be restored.",
            )
        self._finish_restore()

    def _finish_restore(self) -> None:
        self._restore_timer.stop()
        self._pending_restore_position = None
        self._saving_enabled = True
        self._set_restore_state(PlaybackSessionRestoreState.RESTORED)

    def _fail_restore(self, error: Exception) -> None:
        self._restore_timer.stop()
        self._pending_restore_position = None
        self._saving_enabled = False
        self._logger.exception(
            "Playback session restore failed; durable state was preserved",
            exc_info=error,
        )
        code = (
            type(error).__name__
            if isinstance(error, (UserStateError, TypeError, ValueError))
            else "PlaybackSessionRestoreError"
        )
        self.stateError.emit(
            code,
            "The saved playback session is invalid and was not changed.",
        )
        self._set_restore_state(PlaybackSessionRestoreState.FAILED)

    def _report_nonfatal(self, code: str, message: str) -> None:
        self._logger.warning("%s: %s", code, message)
        self.stateError.emit(code, message)

    def _set_restore_state(self, state: PlaybackSessionRestoreState) -> None:
        if state is self._restore_state:
            return
        self._restore_state = state
        self.restoreStateChanged.emit(state)
