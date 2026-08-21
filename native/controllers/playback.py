from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Callable, TypeVar

from PySide6.QtCore import QObject, Property, QUrl, Signal, Slot

from native.domain.media_identity import TrackRef
from native.domain.playback import (
    PlaybackAudioDeviceState,
    PlaybackErrorCode,
    PlaybackItem,
    PlaybackMode,
    PlaybackState,
)
from native.services.playback import PlaybackService
from native.services.playback_items import (
    PlaybackItemAdapterError,
    PlaybackItemAdapterErrorCode,
    PlaybackItemFactory,
)
from native.services.queue import QueueService
from native.services.queue_playback import QueuePlaybackCoordinator

_T = TypeVar("_T")


class PlaybackControllerErrorCode(str, Enum):
    """Stable, QML-facing failures for playback commands and lookups."""

    NO_ERROR = "no_error"
    INVALID_REQUEST = "invalid_request"
    TEMPORARY_SONG_NOT_FOUND = "temporary_song_not_found"
    USER_SONG_NOT_FOUND = "user_song_not_found"
    SONG_FILE_NOT_FOUND = "song_file_not_found"
    SONG_FILE_UNAVAILABLE = "song_file_unavailable"
    SONG_FILE_ACCESS_DENIED = "song_file_access_denied"
    UNSUPPORTED_OR_DAMAGED_AUDIO = "unsupported_or_damaged_audio"
    AUDIO_DEVICE_UNAVAILABLE = "audio_device_unavailable"
    MEDIA_LOAD_FAILED = "media_load_failed"
    LIBRARY_UNAVAILABLE = "library_unavailable"
    UNKNOWN_PLAYBACK_ERROR = "unknown_playback_error"


@dataclass(frozen=True, slots=True)
class _ControllerError:
    code: PlaybackControllerErrorCode
    message: str


_ADAPTER_ERROR_MAP = {
    PlaybackItemAdapterErrorCode.INVALID_ID: _ControllerError(
        PlaybackControllerErrorCode.INVALID_REQUEST,
        "歌曲标识无效。",
    ),
    PlaybackItemAdapterErrorCode.TEMPORARY_SONG_NOT_FOUND: _ControllerError(
        PlaybackControllerErrorCode.TEMPORARY_SONG_NOT_FOUND,
        "临时歌曲已离开当前会话。",
    ),
    PlaybackItemAdapterErrorCode.USER_SONG_NOT_FOUND: _ControllerError(
        PlaybackControllerErrorCode.USER_SONG_NOT_FOUND,
        "用户曲库中没有这首歌曲。",
    ),
    PlaybackItemAdapterErrorCode.FILE_NOT_FOUND: _ControllerError(
        PlaybackControllerErrorCode.SONG_FILE_NOT_FOUND,
        "歌曲文件不存在。",
    ),
    PlaybackItemAdapterErrorCode.INVALID_MEDIA_PATH: _ControllerError(
        PlaybackControllerErrorCode.SONG_FILE_UNAVAILABLE,
        "歌曲文件当前不可用。",
    ),
    PlaybackItemAdapterErrorCode.DATA_ACCESS_FAILED: _ControllerError(
        PlaybackControllerErrorCode.LIBRARY_UNAVAILABLE,
        "曲库当前不可用。",
    ),
}

_SERVICE_ERROR_MAP = {
    PlaybackErrorCode.INVALID_ITEM: _ControllerError(
        PlaybackControllerErrorCode.MEDIA_LOAD_FAILED,
        "媒体资源加载失败。",
    ),
    PlaybackErrorCode.FILE_NOT_FOUND: _ControllerError(
        PlaybackControllerErrorCode.SONG_FILE_NOT_FOUND,
        "歌曲文件不存在。",
    ),
    PlaybackErrorCode.NOT_A_FILE: _ControllerError(
        PlaybackControllerErrorCode.SONG_FILE_UNAVAILABLE,
        "歌曲文件当前不可用。",
    ),
    PlaybackErrorCode.FILE_UNAVAILABLE: _ControllerError(
        PlaybackControllerErrorCode.SONG_FILE_UNAVAILABLE,
        "歌曲文件当前不可用。",
    ),
    PlaybackErrorCode.ACCESS_DENIED: _ControllerError(
        PlaybackControllerErrorCode.SONG_FILE_ACCESS_DENIED,
        "无法访问歌曲文件。",
    ),
    PlaybackErrorCode.RESOURCE_ERROR: _ControllerError(
        PlaybackControllerErrorCode.MEDIA_LOAD_FAILED,
        "媒体资源加载失败。",
    ),
    PlaybackErrorCode.FORMAT_ERROR: _ControllerError(
        PlaybackControllerErrorCode.UNSUPPORTED_OR_DAMAGED_AUDIO,
        "音频格式不受支持或文件已损坏。",
    ),
    PlaybackErrorCode.NETWORK_ERROR: _ControllerError(
        PlaybackControllerErrorCode.MEDIA_LOAD_FAILED,
        "媒体资源加载失败。",
    ),
    PlaybackErrorCode.UNKNOWN_ERROR: _ControllerError(
        PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
        "发生未知播放错误。",
    ),
}


class PlaybackController(QObject):
    """QML-safe application boundary for one formal PlaybackService."""

    currentItemChanged = Signal()
    playbackStateChanged = Signal()
    mediaStatusChanged = Signal()
    positionChanged = Signal()
    durationChanged = Signal()
    progressChanged = Signal()
    seekableChanged = Signal()
    volumeChanged = Signal()
    mutedChanged = Signal()
    errorChanged = Signal()
    audioDeviceChanged = Signal()
    mediaEnded = Signal(str)
    queueChanged = Signal()
    queueCountChanged = Signal()
    queueEmptyChanged = Signal()
    currentQueueEntryChanged = Signal()
    currentQueueIndexChanged = Signal()
    playbackModeChanged = Signal()
    navigationAvailabilityChanged = Signal()
    queueExhausted = Signal()
    queueEntryPlaybackFailed = Signal(str, str)
    queuePlaybackBlocked = Signal(str)

    def __init__(
        self,
        playback_service: PlaybackService,
        item_factory: PlaybackItemFactory,
        queue_service: QueueService,
        queue_coordinator: QueuePlaybackCoordinator,
        *,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(playback_service, PlaybackService):
            raise TypeError("playback_service must be a PlaybackService")
        if not isinstance(item_factory, PlaybackItemFactory):
            raise TypeError("item_factory must be a PlaybackItemFactory")
        if not isinstance(queue_service, QueueService):
            raise TypeError("queue_service must be a QueueService")
        if not isinstance(queue_coordinator, QueuePlaybackCoordinator):
            raise TypeError(
                "queue_coordinator must be a QueuePlaybackCoordinator"
            )
        if queue_coordinator.queue_service is not queue_service:
            raise ValueError(
                "queue_coordinator must use the supplied QueueService"
            )
        if queue_coordinator.playback_service is not playback_service:
            raise ValueError(
                "queue_coordinator must use the supplied PlaybackService"
            )
        super().__init__(parent)
        self._service = playback_service
        self._item_factory = item_factory
        self._queue = queue_service
        self._queue_coordinator = queue_coordinator
        self._logger = logger or logging.getLogger(__name__)
        self._controller_error: _ControllerError | None = None
        self._connect_service_signals()
        self._connect_queue_signals()

    @property
    def playback_service(self) -> PlaybackService:
        return self._service

    @property
    def item_factory(self) -> PlaybackItemFactory:
        return self._item_factory

    @property
    def queue_service(self) -> QueueService:
        return self._queue

    @property
    def queue_coordinator(self) -> QueuePlaybackCoordinator:
        return self._queue_coordinator

    def _connect_service_signals(self) -> None:
        self._service.currentItemChanged.connect(
            self._on_current_item_changed
        )
        self._service.playbackStateChanged.connect(
            self._on_playback_state_changed
        )
        self._service.mediaStatusChanged.connect(
            self._on_media_status_changed
        )
        self._service.positionChanged.connect(self._on_position_changed)
        self._service.durationChanged.connect(self._on_duration_changed)
        self._service.seekableChanged.connect(self._on_seekable_changed)
        self._service.volumeChanged.connect(self._on_volume_changed)
        self._service.mutedChanged.connect(self._on_muted_changed)
        self._service.errorChanged.connect(self._on_service_error_changed)
        self._service.audioDeviceStateChanged.connect(
            self._on_audio_device_changed
        )
        self._service.audioOutputDeviceChanged.connect(
            self._on_audio_device_changed
        )
        self._service.mediaEnded.connect(self._on_media_ended)

    def _connect_queue_signals(self) -> None:
        self._queue.entryAdded.connect(self._on_queue_structure_changed)
        self._queue.entriesAdded.connect(self._on_queue_structure_changed)
        self._queue.entryRemoved.connect(self._on_queue_structure_changed)
        self._queue.entryMoved.connect(self._on_queue_structure_changed)
        self._queue.queueReset.connect(self._on_queue_structure_changed)
        self._queue.countChanged.connect(self._on_queue_count_changed)
        self._queue.isEmptyChanged.connect(self._on_queue_empty_changed)
        self._queue.currentEntryChanged.connect(
            self._on_queue_current_entry_changed
        )
        self._queue.currentIndexChanged.connect(
            self._on_queue_current_index_changed
        )
        self._queue_coordinator.playbackModeChanged.connect(
            self._on_playback_mode_changed
        )
        self._queue_coordinator.navigationAvailabilityChanged.connect(
            self._on_navigation_availability_changed
        )
        self._queue_coordinator.queueExhausted.connect(
            self.queueExhausted.emit
        )
        self._queue_coordinator.entryPlaybackFailed.connect(
            self._on_queue_entry_playback_failed
        )
        self._queue_coordinator.queuePlaybackBlocked.connect(
            self.queuePlaybackBlocked.emit
        )

    def get_has_current_item(self) -> bool:
        return self._service.current_item is not None

    hasCurrentItem = Property(
        bool,
        get_has_current_item,
        notify=currentItemChanged,
        final=True,
    )

    def get_current_item_id(self) -> str:
        item = self._service.current_item
        return "" if item is None else item.track_ref.canonical_key

    currentItemId = Property(
        str,
        get_current_item_id,
        notify=currentItemChanged,
        final=True,
    )

    def get_current_origin(self) -> str:
        item = self._service.current_item
        return "" if item is None else item.track_ref.source.value

    currentOrigin = Property(
        str,
        get_current_origin,
        notify=currentItemChanged,
        final=True,
    )

    def get_current_title(self) -> str:
        item = self._service.current_item
        return "" if item is None else item.title or ""

    currentTitle = Property(
        str,
        get_current_title,
        notify=currentItemChanged,
        final=True,
    )

    def get_current_artist(self) -> str:
        item = self._service.current_item
        return "" if item is None else item.artist or ""

    currentArtist = Property(
        str,
        get_current_artist,
        notify=currentItemChanged,
        final=True,
    )

    def get_current_album(self) -> str:
        item = self._service.current_item
        return "" if item is None else item.album or ""

    currentAlbum = Property(
        str,
        get_current_album,
        notify=currentItemChanged,
        final=True,
    )

    def get_current_artwork_url(self) -> QUrl:
        item = self._service.current_item
        if item is None or item.artwork_path is None:
            return QUrl()
        return QUrl.fromLocalFile(str(item.artwork_path))

    currentArtworkUrl = Property(
        QUrl,
        get_current_artwork_url,
        notify=currentItemChanged,
        final=True,
    )

    def get_current_media_name(self) -> str:
        """Return only a file name; never expose a complete local audio path."""

        item = self._service.current_item
        return "" if item is None else item.media_path.name

    currentMediaName = Property(
        str,
        get_current_media_name,
        notify=currentItemChanged,
        final=True,
    )

    def get_is_playing(self) -> bool:
        return self._service.playback_state is PlaybackState.PLAYING

    isPlaying = Property(
        bool,
        get_is_playing,
        notify=playbackStateChanged,
        final=True,
    )

    def get_is_paused(self) -> bool:
        return self._service.playback_state is PlaybackState.PAUSED

    isPaused = Property(
        bool,
        get_is_paused,
        notify=playbackStateChanged,
        final=True,
    )

    def get_is_stopped(self) -> bool:
        return self._service.playback_state is PlaybackState.STOPPED

    isStopped = Property(
        bool,
        get_is_stopped,
        notify=playbackStateChanged,
        final=True,
    )

    def get_playback_state(self) -> str:
        return self._service.playback_state.value

    playbackState = Property(
        str,
        get_playback_state,
        notify=playbackStateChanged,
        final=True,
    )

    def get_media_status(self) -> str:
        return self._service.media_status.value

    mediaStatus = Property(
        str,
        get_media_status,
        notify=mediaStatusChanged,
        final=True,
    )

    def get_position(self) -> int:
        return self._service.position

    position = Property(
        int,
        get_position,
        notify=positionChanged,
        final=True,
    )

    def get_duration(self) -> int:
        return self._service.duration

    duration = Property(
        int,
        get_duration,
        notify=durationChanged,
        final=True,
    )

    def get_progress(self) -> float:
        duration = self._service.duration
        if duration <= 0:
            return 0.0
        return max(0.0, min(float(self._service.position) / duration, 1.0))

    progress = Property(
        float,
        get_progress,
        notify=progressChanged,
        final=True,
    )

    def get_seekable(self) -> bool:
        return self._service.seekable

    seekable = Property(
        bool,
        get_seekable,
        notify=seekableChanged,
        final=True,
    )

    def get_volume(self) -> float:
        return self._service.volume

    volume = Property(
        float,
        get_volume,
        notify=volumeChanged,
        final=True,
    )

    def get_muted(self) -> bool:
        return self._service.muted

    muted = Property(
        bool,
        get_muted,
        notify=mutedChanged,
        final=True,
    )

    def get_has_error(self) -> bool:
        return self._active_error() is not None

    hasError = Property(
        bool,
        get_has_error,
        notify=errorChanged,
        final=True,
    )

    def get_error_code(self) -> str:
        error = self._active_error()
        return (
            PlaybackControllerErrorCode.NO_ERROR.value
            if error is None
            else error.code.value
        )

    errorCode = Property(
        str,
        get_error_code,
        notify=errorChanged,
        final=True,
    )

    def get_error_message(self) -> str:
        error = self._active_error()
        return "" if error is None else error.message

    errorMessage = Property(
        str,
        get_error_message,
        notify=errorChanged,
        final=True,
    )

    def get_audio_device_available(self) -> bool:
        return (
            self._service.audio_device_state
            is PlaybackAudioDeviceState.DEFAULT_AVAILABLE
        )

    audioDeviceAvailable = Property(
        bool,
        get_audio_device_available,
        notify=audioDeviceChanged,
        final=True,
    )

    def get_audio_device_description(self) -> str:
        return self._service.audio_device_description

    audioDeviceDescription = Property(
        str,
        get_audio_device_description,
        notify=audioDeviceChanged,
        final=True,
    )

    def get_queue_count(self) -> int:
        return self._queue.count

    queueCount = Property(
        int,
        get_queue_count,
        notify=queueCountChanged,
        final=True,
    )

    def get_queue_empty(self) -> bool:
        return self._queue.is_empty

    queueEmpty = Property(
        bool,
        get_queue_empty,
        notify=queueEmptyChanged,
        final=True,
    )

    def get_current_queue_entry_id(self) -> str:
        return self._queue.current_entry_id or ""

    currentQueueEntryId = Property(
        str,
        get_current_queue_entry_id,
        notify=currentQueueEntryChanged,
        final=True,
    )

    def get_current_queue_index(self) -> int:
        return self._queue.current_index

    currentQueueIndex = Property(
        int,
        get_current_queue_index,
        notify=currentQueueIndexChanged,
        final=True,
    )

    def get_has_queue_current(self) -> bool:
        return self._queue.current_entry_id is not None

    hasQueueCurrent = Property(
        bool,
        get_has_queue_current,
        notify=currentQueueEntryChanged,
        final=True,
    )

    def get_playback_mode(self) -> str:
        return self._queue_coordinator.playback_mode.value

    playbackMode = Property(
        str,
        get_playback_mode,
        notify=playbackModeChanged,
        final=True,
    )

    def get_can_go_previous(self) -> bool:
        return self._queue_coordinator.can_go_previous

    canGoPrevious = Property(
        bool,
        get_can_go_previous,
        notify=navigationAvailabilityChanged,
        final=True,
    )

    def get_can_go_next(self) -> bool:
        return self._queue_coordinator.can_go_next

    canGoNext = Property(
        bool,
        get_can_go_next,
        notify=navigationAvailabilityChanged,
        final=True,
    )

    @Slot(str, result=bool)
    def playTemporarySong(self, identity: str) -> bool:
        return self._resolve_load_and_play(
            lambda: self._item_factory.from_temporary_song(identity)
        )

    @Slot(str, result=bool)
    def playUserSong(self, public_id: str) -> bool:
        return self._resolve_load_and_play(
            lambda: self._item_factory.from_user_song(public_id)
        )

    @Slot(str, result=bool)
    def playTrack(self, track_key: str) -> bool:
        return self._resolve_load_and_play(
            lambda: self._item_factory.from_track_ref(
                self._parse_track_key(track_key)
            )
        )

    @Slot(str, result=str)
    def enqueueTemporarySong(self, identity: str) -> str:
        return self._resolve_and_enqueue(
            lambda: self._item_factory.from_temporary_song(identity)
        )

    @Slot(str, result=str)
    def enqueueUserSong(self, public_id: str) -> str:
        return self._resolve_and_enqueue(
            lambda: self._item_factory.from_user_song(public_id)
        )

    @Slot(str, result=str)
    def enqueueTrack(self, track_key: str) -> str:
        return self._resolve_and_enqueue(
            lambda: self._item_factory.from_track_ref(
                self._parse_track_key(track_key)
            )
        )

    @Slot(str, result=str)
    def enqueueNextTrack(self, track_key: str) -> str:
        return self._resolve_and_insert_next(
            lambda: self._item_factory.from_track_ref(
                self._parse_track_key(track_key)
            )
        )

    @Slot(str, result=str)
    def enqueueAndPlayTemporarySong(self, identity: str) -> str:
        return self._resolve_enqueue_and_play(
            lambda: self._item_factory.from_temporary_song(identity)
        )

    @Slot(str, result=str)
    def enqueueAndPlayUserSong(self, public_id: str) -> str:
        return self._resolve_enqueue_and_play(
            lambda: self._item_factory.from_user_song(public_id)
        )

    @Slot(str, result=str)
    def enqueueAndPlayTrack(self, track_key: str) -> str:
        return self._resolve_enqueue_and_play(
            lambda: self._item_factory.from_track_ref(
                self._parse_track_key(track_key)
            )
        )

    @staticmethod
    def _parse_track_key(track_key: str) -> TrackRef:
        try:
            return TrackRef.parse(track_key)
        except (TypeError, ValueError) as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_ID,
                "Track identity is invalid.",
            ) from exc

    def _resolve_and_enqueue(
        self,
        resolver: Callable[[], PlaybackItem],
    ) -> str:
        item = self._resolve_item(resolver)
        if item is None:
            return ""
        try:
            return self._queue.enqueue(item).entry_id
        except Exception:
            self._logger.exception("Unexpected playback queue enqueue failure")
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "无法将这首歌曲添加到播放队列。",
                )
            )
            return ""

    def _resolve_and_insert_next(
        self,
        resolver: Callable[[], PlaybackItem],
    ) -> str:
        item = self._resolve_item(resolver)
        if item is None:
            return ""
        target_index = (
            self._queue.current_index + 1
            if self._queue.current_index >= 0
            else 0
        )
        try:
            return self._queue.insert(target_index, item).entry_id
        except Exception:
            self._logger.exception(
                "Unexpected playback queue next-insert failure"
            )
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "无法将这首歌曲添加到下一首。",
                )
            )
            return ""

    def _resolve_enqueue_and_play(
        self,
        resolver: Callable[[], PlaybackItem],
    ) -> str:
        entry_id = self._resolve_and_enqueue(resolver)
        if not entry_id:
            return ""
        if self._queue_coordinator.play_entry(entry_id):
            return entry_id
        return ""

    def _resolve_item(
        self,
        resolver: Callable[[], PlaybackItem],
    ) -> PlaybackItem | None:
        self._clear_controller_error()
        try:
            return resolver()
        except PlaybackItemAdapterError as exc:
            self._set_controller_error(_ADAPTER_ERROR_MAP[exc.code])
            return None
        except Exception:
            self._logger.exception(
                "Unexpected playback item resolution failure"
            )
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "发生未知播放错误。",
                )
            )
            return None

    def _resolve_load_and_play(
        self,
        resolver: Callable[[], PlaybackItem],
    ) -> bool:
        item = self._resolve_item(resolver)
        if item is None:
            return False
        current = self._service.current_item
        if (
            current is not None
            and current.track_ref == item.track_ref
            and not self._service.has_error
        ):
            if self._service.playback_state is PlaybackState.PLAYING:
                return True
            return self._safe_bool_command(self._service.play)
        self._queue_coordinator.detach_from_queue()
        try:
            if not self._service.load(item):
                return False
            return self._service.play()
        except Exception:
            self._logger.exception(
                "Unexpected playback service command failure for item=%r",
                item.track_ref.canonical_key,
            )
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "发生未知播放错误。",
                )
            )
            return False

    @Slot(result=bool)
    def play(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(self._service.play)

    @Slot(result=bool)
    def pause(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(self._service.pause)

    @Slot(result=bool)
    def togglePlayPause(self) -> bool:
        self._clear_controller_error()
        if self._service.playback_state is PlaybackState.PLAYING:
            return self._safe_bool_command(self._service.pause)
        if (
            self._service.playback_state
            in {PlaybackState.PAUSED, PlaybackState.STOPPED}
            and self._service.has_media
        ):
            return self._safe_bool_command(self._service.play)
        return False

    @Slot(result=bool)
    def stop(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(self._service.stop)

    @Slot(result=bool)
    def clear(self) -> bool:
        had_controller_error = self._controller_error is not None
        self._queue_coordinator.detach_from_queue()
        result = self._safe_bool_command(self._service.clear)
        self._clear_controller_error()
        return result or had_controller_error

    @Slot(str, result=bool)
    def playQueueEntry(self, entry_id: str) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(
            lambda: self._queue_coordinator.play_entry(entry_id)
        )

    @Slot(int, result=bool)
    def playQueueIndex(self, index: int) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(
            lambda: self._queue_coordinator.play_index(index)
        )

    @Slot(result=bool)
    def playQueueCurrent(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(
            self._queue_coordinator.play_current
        )

    @Slot(result=bool)
    def previous(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(self._queue_coordinator.previous)

    @Slot(result=bool)
    def next(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(self._queue_coordinator.next)

    @Slot(str, result=bool)
    def setPlaybackMode(self, mode: str) -> bool:
        self._clear_controller_error()
        if self._queue_coordinator.set_playback_mode(mode):
            return True
        self._set_controller_error(
            _ControllerError(
                PlaybackControllerErrorCode.INVALID_REQUEST,
                "The playback mode is invalid.",
            )
        )
        return False

    @Slot(str, result=bool)
    def removeQueueEntry(self, entry_id: str) -> bool:
        self._clear_controller_error()
        try:
            return self._queue.remove(entry_id)
        except (TypeError, ValueError):
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.INVALID_REQUEST,
                    "The queue entry identifier is invalid.",
                )
            )
            return False

    @Slot(str, int, result=bool)
    def moveQueueEntry(self, entry_id: str, target_index: int) -> bool:
        self._clear_controller_error()
        try:
            return self._queue.move(entry_id, target_index)
        except (TypeError, ValueError):
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.INVALID_REQUEST,
                    "The queue move request is invalid.",
                )
            )
            return False

    @Slot(result=bool)
    def clearQueue(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(self._queue.clear)

    @Slot(result=bool)
    def clearQueueCurrent(self) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(
            self._queue_coordinator.detach_from_queue
        )

    @Slot(int, result=bool)
    def seek(self, milliseconds: int) -> bool:
        self._clear_controller_error()
        return self._safe_bool_command(
            lambda: self._service.seek(milliseconds)
        )

    @Slot(float, result=float)
    def setVolume(self, value: float) -> float:
        self._clear_controller_error()
        try:
            return self._service.set_volume(value)
        except (TypeError, ValueError):
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.INVALID_REQUEST,
                    "音量值无效。",
                )
            )
            return self._service.volume
        except Exception:
            self._logger.exception("Unexpected volume command failure")
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "无法调整音量。",
                )
            )
            return self._service.volume

    @Slot(bool, result=bool)
    def setMuted(self, muted: bool) -> bool:
        self._clear_controller_error()
        try:
            return self._service.set_muted(muted)
        except Exception:
            self._logger.exception("Unexpected mute command failure")
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "无法更改静音状态。",
                )
            )
            return self._service.muted

    def _safe_bool_command(self, command: Callable[[], _T]) -> bool:
        try:
            return bool(command())
        except Exception:
            self._logger.exception("Unexpected playback command failure")
            self._set_controller_error(
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "发生未知播放错误。",
                )
            )
            return False

    def _active_error(self) -> _ControllerError | None:
        if self._controller_error is not None:
            return self._controller_error
        if not self._service.has_error:
            return None
        if self._service.error_code is PlaybackErrorCode.NO_ERROR:
            return None
        return _SERVICE_ERROR_MAP.get(
            self._service.error_code,
            _ControllerError(
                PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                "发生未知播放错误。",
            ),
        )

    def _set_controller_error(self, error: _ControllerError) -> None:
        if error == self._controller_error:
            return
        self._controller_error = error
        self.errorChanged.emit()

    def _clear_controller_error(self) -> None:
        if self._controller_error is None:
            return
        self._controller_error = None
        self.errorChanged.emit()

    def _on_current_item_changed(self, unused_item: object) -> None:
        self.currentItemChanged.emit()

    def _on_playback_state_changed(self, unused_state: object) -> None:
        self.playbackStateChanged.emit()

    def _on_media_status_changed(self, unused_status: object) -> None:
        self.mediaStatusChanged.emit()

    def _on_position_changed(self, unused_position: int) -> None:
        self.positionChanged.emit()
        self.progressChanged.emit()

    def _on_duration_changed(self, unused_duration: int) -> None:
        self.durationChanged.emit()
        self.progressChanged.emit()

    def _on_seekable_changed(self, unused_seekable: bool) -> None:
        self.seekableChanged.emit()

    def _on_volume_changed(self, unused_volume: float) -> None:
        self.volumeChanged.emit()

    def _on_muted_changed(self, unused_muted: bool) -> None:
        self.mutedChanged.emit()

    def _on_service_error_changed(self, unused_error: object) -> None:
        self.errorChanged.emit()

    def _on_audio_device_changed(self, unused_value: object = None) -> None:
        self.audioDeviceChanged.emit()

    def _on_media_ended(self, item: PlaybackItem) -> None:
        self.mediaEnded.emit(item.track_ref.canonical_key)

    def _on_queue_structure_changed(self, *unused: object) -> None:
        self.queueChanged.emit()

    def _on_queue_count_changed(self, unused_count: int) -> None:
        self.queueCountChanged.emit()

    def _on_queue_empty_changed(self, unused_empty: bool) -> None:
        self.queueEmptyChanged.emit()

    def _on_queue_current_entry_changed(
        self,
        unused_entry: object,
    ) -> None:
        self.currentQueueEntryChanged.emit()

    def _on_queue_current_index_changed(self, unused_index: int) -> None:
        self.currentQueueIndexChanged.emit()

    def _on_playback_mode_changed(self, unused_mode: PlaybackMode) -> None:
        self.playbackModeChanged.emit()

    def _on_navigation_availability_changed(
        self,
        unused_previous: bool,
        unused_next: bool,
    ) -> None:
        self.navigationAvailabilityChanged.emit()

    def _on_queue_entry_playback_failed(
        self,
        entry_id: str,
        error_code: str,
    ) -> None:
        self.queueEntryPlaybackFailed.emit(entry_id, error_code)
        if self._service.error_code is not PlaybackErrorCode.NO_ERROR:
            return
        try:
            service_code = PlaybackErrorCode(error_code)
        except ValueError:
            service_code = PlaybackErrorCode.UNKNOWN_ERROR
        self._set_controller_error(
            _SERVICE_ERROR_MAP.get(
                service_code,
                _ControllerError(
                    PlaybackControllerErrorCode.UNKNOWN_PLAYBACK_ERROR,
                    "发生未知播放错误。",
                ),
            )
        )
