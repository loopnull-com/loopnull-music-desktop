from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

from PySide6.QtCore import QCoreApplication, QObject, QThread, QTimer, Signal, Slot

from native.core.errors import UserStateError, UserStateSchemaError
from native.domain.media_identity import TrackRef
from native.domain.playback import PlaybackError, PlaybackItem, PlaybackState
from native.repositories.user_state import (
    UserStateRepository,
    decode_persistent_track_ref,
    format_utc_timestamp,
)
from native.services.playback import PlaybackService
from native.services.playback_engagement import (
    TRACKER_TICK_INTERVAL_MS,
    MonotonicClock,
    PlaybackEngagementTracker,
)

UtcClock = Callable[[], datetime]


class UserStateService(QObject):
    """Qt application service for favorites and playback engagement."""

    favoriteChanged = Signal(str, bool)
    recentPlayChanged = Signal(str)
    playCountChanged = Signal(str, int)
    stateError = Signal(str, str)

    def __init__(
        self,
        repository: UserStateRepository,
        playback_service: PlaybackService,
        *,
        monotonic_clock: MonotonicClock = time.monotonic,
        utc_clock: UtcClock | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(repository, UserStateRepository):
            raise TypeError("repository must be UserStateRepository")
        if not isinstance(playback_service, PlaybackService):
            raise TypeError("playback_service must be PlaybackService")
        if not repository.initialized:
            raise UserStateSchemaError(
                "The user-state repository must be initialized explicitly."
            )
        if utc_clock is not None and not callable(utc_clock):
            raise TypeError("utc_clock must be callable or None")
        application = QCoreApplication.instance()
        if application is None or QThread.currentThread() != application.thread():
            raise RuntimeError(
                "UserStateService must be created on the Qt application thread"
            )
        super().__init__(parent)
        self._repository = repository
        self._playback = playback_service
        self._logger = logger or logging.getLogger(__name__)
        self._utc_clock = utc_clock or (lambda: datetime.now(UTC))
        self._tracker = PlaybackEngagementTracker(
            on_playback_started=self._record_playback_started,
            on_play_count=self._increment_play_count,
            monotonic_clock=monotonic_clock,
        )
        self._timer = QTimer(self)
        self._timer.setInterval(TRACKER_TICK_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)
        self._connect_playback()
        self._synchronize_current_media()

    @property
    def repository(self) -> UserStateRepository:
        return self._repository

    @property
    def playback_service(self) -> PlaybackService:
        return self._playback

    @property
    def engagement_tracker(self) -> PlaybackEngagementTracker:
        return self._tracker

    @Slot(str, result=bool)
    def isFavorite(self, track_key: str) -> bool:
        try:
            return self._repository.is_favorite(self._decode(track_key))
        except Exception as exc:
            self._report_error(exc, operation="query_favorite")
            return False

    @Slot(str, result=bool)
    def addFavorite(self, track_key: str) -> bool:
        try:
            track_ref = self._decode(track_key)
            added = self._repository.add_favorite(
                track_ref,
                favorited_at_utc=self._timestamp(),
            )
        except Exception as exc:
            self._report_error(exc, operation="add_favorite")
            return False
        if added:
            self.favoriteChanged.emit(track_ref.canonical_key, True)
        return added

    @Slot(str, result=bool)
    def removeFavorite(self, track_key: str) -> bool:
        try:
            track_ref = self._decode(track_key)
            removed = self._repository.remove_favorite(track_ref)
        except Exception as exc:
            self._report_error(exc, operation="remove_favorite")
            return False
        if removed:
            self.favoriteChanged.emit(track_ref.canonical_key, False)
        return removed

    @Slot(str, result=bool)
    def toggleFavorite(self, track_key: str) -> bool:
        try:
            track_ref = self._decode(track_key)
            if self._repository.is_favorite(track_ref):
                changed = self._repository.remove_favorite(track_ref)
                is_favorite = False
            else:
                changed = self._repository.add_favorite(
                    track_ref,
                    favorited_at_utc=self._timestamp(),
                )
                is_favorite = True
        except Exception as exc:
            self._report_error(exc, operation="toggle_favorite")
            return False
        if changed:
            self.favoriteChanged.emit(track_ref.canonical_key, is_favorite)
        return changed

    def _connect_playback(self) -> None:
        self._playback.currentItemChanged.connect(self._on_current_item_changed)
        self._playback.mediaStatusChanged.connect(self._on_media_status_changed)
        self._playback.playbackStateChanged.connect(
            self._on_playback_state_changed
        )
        self._playback.durationChanged.connect(self._on_duration_changed)
        self._playback.mediaEnded.connect(self._on_media_ended)
        self._playback.errorChanged.connect(self._on_playback_error)

    @Slot(object)
    def _on_current_item_changed(self, unused_item: object) -> None:
        self._synchronize_current_media()
        self._update_timer()

    @Slot(object)
    def _on_media_status_changed(self, unused_status: object) -> None:
        self._synchronize_current_media()

    @Slot(object)
    def _on_playback_state_changed(self, state: object) -> None:
        self._synchronize_current_media()
        if isinstance(state, PlaybackState):
            self._tracker.playback_state_changed(
                self._playback.media_generation,
                state,
            )
        self._update_timer()

    @Slot(int)
    def _on_duration_changed(self, duration_ms: int) -> None:
        self._synchronize_current_media()
        self._tracker.duration_changed(
            self._playback.media_generation,
            max(0, int(duration_ms)),
        )
        self._update_timer()

    @Slot(object)
    def _on_media_ended(self, item: object) -> None:
        if isinstance(item, PlaybackItem):
            self._tracker.media_ended(
                self._playback.media_generation,
                item.track_ref,
            )
        self._update_timer()

    @Slot(object)
    def _on_playback_error(self, error: object) -> None:
        if (
            isinstance(error, PlaybackError)
            and self._playback.error_generation
            == self._playback.media_generation
        ):
            self._tracker.playback_error(self._playback.media_generation)
        self._update_timer()

    @Slot()
    def _on_tick(self) -> None:
        self._synchronize_current_media()
        self._tracker.tick(self._playback.media_generation)
        self._update_timer()

    def _synchronize_current_media(self) -> None:
        item = self._playback.current_item
        self._tracker.replace_media(
            self._playback.media_generation,
            None if item is None else item.track_ref,
            self._playback.duration,
        )

    def _update_timer(self) -> None:
        if self._tracker.is_timing:
            if not self._timer.isActive():
                self._timer.start()
        elif self._timer.isActive():
            self._timer.stop()

    def _record_playback_started(self, track_ref: TrackRef) -> bool:
        try:
            self._repository.record_playback_started(
                track_ref,
                played_at_utc=self._timestamp(),
            )
        except Exception as exc:
            self._report_error(exc, operation="record_playback_started")
            return False
        self.recentPlayChanged.emit(track_ref.canonical_key)
        return True

    def _increment_play_count(self, track_ref: TrackRef) -> bool:
        try:
            stats = self._repository.increment_play_count(
                track_ref,
                counted_at_utc=self._timestamp(),
            )
        except Exception as exc:
            self._report_error(exc, operation="increment_play_count")
            return False
        self.playCountChanged.emit(track_ref.canonical_key, stats.play_count)
        return True

    @staticmethod
    def _decode(track_key: str) -> TrackRef:
        return decode_persistent_track_ref(track_key)

    def _timestamp(self) -> str:
        return format_utc_timestamp(self._utc_clock())

    def _report_error(self, error: Exception, *, operation: str) -> None:
        self._logger.exception(
            "UserStateService could not %s",
            operation,
            exc_info=error,
        )
        code = (
            type(error).__name__
            if isinstance(error, (UserStateError, TypeError, ValueError))
            else "UserStateOperationError"
        )
        self.stateError.emit(code, "The user-state operation could not be completed.")
