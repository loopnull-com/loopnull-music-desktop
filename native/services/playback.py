from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtCore import (
    QCoreApplication,
    QObject,
    QThread,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

from native.domain.playback import (
    PlaybackAudioDeviceState,
    PlaybackError,
    PlaybackErrorCode,
    PlaybackItem,
    PlaybackMediaStatus,
    PlaybackState,
)


DEFAULT_AUDIO_DEVICE_REFRESH_DEBOUNCE_MS: Final = 100


def _qt_enum_value(value: object) -> int | None:
    raw_value = getattr(value, "value", value)
    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return None


_PLAYBACK_STATE_MAP: Final = {
    _qt_enum_value(QMediaPlayer.PlaybackState.StoppedState): (
        PlaybackState.STOPPED
    ),
    _qt_enum_value(QMediaPlayer.PlaybackState.PlayingState): (
        PlaybackState.PLAYING
    ),
    _qt_enum_value(QMediaPlayer.PlaybackState.PausedState): (
        PlaybackState.PAUSED
    ),
}
_MEDIA_STATUS_MAP: Final = {
    _qt_enum_value(QMediaPlayer.MediaStatus.NoMedia): (
        PlaybackMediaStatus.NO_MEDIA
    ),
    _qt_enum_value(QMediaPlayer.MediaStatus.LoadingMedia): (
        PlaybackMediaStatus.LOADING
    ),
    _qt_enum_value(QMediaPlayer.MediaStatus.LoadedMedia): (
        PlaybackMediaStatus.LOADED
    ),
    _qt_enum_value(QMediaPlayer.MediaStatus.StalledMedia): (
        PlaybackMediaStatus.STALLED
    ),
    _qt_enum_value(QMediaPlayer.MediaStatus.BufferingMedia): (
        PlaybackMediaStatus.BUFFERING
    ),
    _qt_enum_value(QMediaPlayer.MediaStatus.BufferedMedia): (
        PlaybackMediaStatus.BUFFERED
    ),
    _qt_enum_value(QMediaPlayer.MediaStatus.EndOfMedia): (
        PlaybackMediaStatus.END_OF_MEDIA
    ),
    _qt_enum_value(QMediaPlayer.MediaStatus.InvalidMedia): (
        PlaybackMediaStatus.INVALID
    ),
}
_QT_ERROR_MAP: Final = {
    _qt_enum_value(QMediaPlayer.Error.ResourceError): (
        PlaybackErrorCode.RESOURCE_ERROR
    ),
    _qt_enum_value(QMediaPlayer.Error.FormatError): (
        PlaybackErrorCode.FORMAT_ERROR
    ),
    _qt_enum_value(QMediaPlayer.Error.NetworkError): (
        PlaybackErrorCode.NETWORK_ERROR
    ),
    _qt_enum_value(QMediaPlayer.Error.AccessDeniedError): (
        PlaybackErrorCode.ACCESS_DENIED
    ),
}
_QT_NO_ERROR: Final = _qt_enum_value(QMediaPlayer.Error.NoError)


@dataclass(frozen=True, slots=True)
class PlaybackBackend:
    """Narrow construction seam for deterministic Qt-signal tests."""

    player: QObject
    audio_output: QObject
    media_devices: QObject

    def __post_init__(self) -> None:
        for field in ("player", "audio_output", "media_devices"):
            if not isinstance(getattr(self, field), QObject):
                raise TypeError(f"{field} must be a QObject")


class PlaybackService(QObject):
    """Own and coordinate exactly one resolved local media item."""

    currentItemAboutToChange = Signal(object, int, int)
    currentItemChanged = Signal(object)
    hasMediaChanged = Signal(bool)
    playbackStateChanged = Signal(object)
    mediaStatusChanged = Signal(object)
    positionChanged = Signal(int)
    durationChanged = Signal(int)
    seekableChanged = Signal(bool)
    volumeChanged = Signal(float)
    mutedChanged = Signal(bool)
    errorChanged = Signal(object)
    hasErrorChanged = Signal(bool)
    audioDeviceStateChanged = Signal(object)
    audioOutputDeviceChanged = Signal()
    mediaEnded = Signal(object)
    seekCompleted = Signal(int, int)
    stopCompleted = Signal(int, int)

    def __init__(
        self,
        *,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
        backend: PlaybackBackend | None = None,
    ) -> None:
        application = QCoreApplication.instance()
        if application is None:
            raise RuntimeError(
                "PlaybackService requires an existing Qt application"
            )
        if QThread.currentThread() != application.thread():
            raise RuntimeError(
                "PlaybackService must be created on the Qt application thread"
            )
        if parent is not None and parent.thread() != QThread.currentThread():
            raise RuntimeError(
                "PlaybackService parent must belong to the application thread"
            )

        super().__init__(parent)
        self._logger = logger or logging.getLogger(__name__)
        active_backend = backend or self._create_qt_backend()
        self._validate_backend(active_backend)
        self._player = active_backend.player
        self._audio_output = active_backend.audio_output
        self._media_devices = active_backend.media_devices
        self._adopt_backend_objects()
        self._player.setAudioOutput(self._audio_output)

        self._current_item: PlaybackItem | None = None
        self._expected_source = QUrl()
        self._load_generation = 0
        self._ended_generation: int | None = None
        self._playback_state = self._mapped_initial_playback_state()
        self._media_status = self._mapped_initial_media_status()
        self._position = max(0, int(self._player.position()))
        self._duration = max(0, int(self._player.duration()))
        self._seekable = bool(self._player.isSeekable())
        self._volume = self._clamp_volume(self._audio_output.volume())
        self._muted = bool(self._audio_output.isMuted())
        self._error: PlaybackError | None = None
        self._error_generation: int | None = None
        self._audio_device_state = (
            PlaybackAudioDeviceState.NO_OUTPUT_DEVICE
        )
        self._audio_device_key: bytes | None = None
        self._audio_device_description = ""
        self._shutdown = False
        self._audio_device_refresh_timer = QTimer(self)
        self._audio_device_refresh_timer.setSingleShot(True)
        self._audio_device_refresh_timer.setInterval(
            DEFAULT_AUDIO_DEVICE_REFRESH_DEBOUNCE_MS
        )
        self._audio_device_refresh_timer.timeout.connect(
            self._apply_audio_outputs_changed
        )

        self._connect_backend_signals()
        self._refresh_default_audio_output(initial=True)

    def _create_qt_backend(self) -> PlaybackBackend:
        audio_output = QAudioOutput(self)
        player = QMediaPlayer(self)
        media_devices = QMediaDevices(self)
        return PlaybackBackend(
            player=player,
            audio_output=audio_output,
            media_devices=media_devices,
        )

    @staticmethod
    def _validate_backend(backend: PlaybackBackend) -> None:
        if not isinstance(backend, PlaybackBackend):
            raise TypeError("backend must be PlaybackBackend or None")
        required_members = {
            backend.player: (
                "duration",
                "durationChanged",
                "error",
                "errorOccurred",
                "errorString",
                "isSeekable",
                "mediaStatus",
                "mediaStatusChanged",
                "pause",
                "play",
                "playbackState",
                "playbackStateChanged",
                "position",
                "positionChanged",
                "seekableChanged",
                "setAudioOutput",
                "setPosition",
                "setSource",
                "source",
                "stop",
            ),
            backend.audio_output: (
                "device",
                "deviceChanged",
                "isMuted",
                "mutedChanged",
                "setDevice",
                "setMuted",
                "setVolume",
                "volume",
                "volumeChanged",
            ),
            backend.media_devices: (
                "audioOutputs",
                "audioOutputsChanged",
                "defaultAudioOutput",
            ),
        }
        for obj, members in required_members.items():
            missing = tuple(
                member for member in members if not hasattr(obj, member)
            )
            if missing:
                raise TypeError(
                    f"{type(obj).__name__} is missing backend members: "
                    f"{', '.join(missing)}"
                )

    def _adopt_backend_objects(self) -> None:
        for obj in (
            self._player,
            self._audio_output,
            self._media_devices,
        ):
            if obj.thread() != self.thread():
                raise RuntimeError(
                    "Playback backend objects must belong to the service thread"
                )
            if obj.parent() is not self:
                obj.setParent(self)
            if obj.parent() is not self:
                raise RuntimeError(
                    "Playback backend objects must be owned by the service"
                )

    def _connect_backend_signals(self) -> None:
        self._player.playbackStateChanged.connect(
            self._on_playback_state_changed
        )
        self._player.mediaStatusChanged.connect(
            self._on_media_status_changed
        )
        self._player.positionChanged.connect(self._on_position_changed)
        self._player.durationChanged.connect(self._on_duration_changed)
        self._player.seekableChanged.connect(self._on_seekable_changed)
        self._player.errorOccurred.connect(self._on_error_occurred)
        self._audio_output.volumeChanged.connect(
            self._on_volume_changed
        )
        self._audio_output.mutedChanged.connect(self._on_muted_changed)
        self._audio_output.deviceChanged.connect(
            self._on_audio_output_device_changed
        )
        self._media_devices.audioOutputsChanged.connect(
            self._on_audio_outputs_changed
        )

    def _mapped_initial_playback_state(self) -> PlaybackState:
        state = _PLAYBACK_STATE_MAP.get(
            _qt_enum_value(self._player.playbackState())
        )
        if state is None:
            self._logger.warning(
                "Unknown initial QMediaPlayer playback state; using stopped"
            )
            return PlaybackState.STOPPED
        return state

    def _mapped_initial_media_status(self) -> PlaybackMediaStatus:
        status = _MEDIA_STATUS_MAP.get(
            _qt_enum_value(self._player.mediaStatus())
        )
        if status is None:
            self._logger.warning(
                "Unknown initial QMediaPlayer media status; using no-media"
            )
            return PlaybackMediaStatus.NO_MEDIA
        return status

    @property
    def current_item(self) -> PlaybackItem | None:
        return self._current_item

    @property
    def media_generation(self) -> int:
        """Return the current source generation for stale-event guards."""

        return self._load_generation

    @property
    def has_media(self) -> bool:
        return self._current_item is not None

    @property
    def playback_state(self) -> PlaybackState:
        return self._playback_state

    @property
    def media_status(self) -> PlaybackMediaStatus:
        return self._media_status

    @property
    def position(self) -> int:
        return self._position

    @property
    def duration(self) -> int:
        return self._duration

    @property
    def seekable(self) -> bool:
        return self._seekable

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def muted(self) -> bool:
        return self._muted

    @property
    def error(self) -> PlaybackError | None:
        return self._error

    @property
    def error_code(self) -> PlaybackErrorCode:
        if self._error is None:
            return PlaybackErrorCode.NO_ERROR
        return self._error.code

    @property
    def error_generation(self) -> int | None:
        """Identify errors emitted by the active Qt media generation."""

        return self._error_generation

    @property
    def has_error(self) -> bool:
        return self._error is not None

    @property
    def audio_device_state(self) -> PlaybackAudioDeviceState:
        return self._audio_device_state

    @property
    def audio_device_description(self) -> str:
        return self._audio_device_description

    def load(self, item: PlaybackItem) -> bool:
        """Validate and load one local item without starting playback."""

        self._clear_error()
        if not isinstance(item, PlaybackItem):
            self._record_load_failure(
                PlaybackErrorCode.INVALID_ITEM,
                "Playback input is not a PlaybackItem.",
            )
            return False

        path = self._validate_local_media_path(item.media_path)
        if path is None:
            return False
        source = QUrl.fromLocalFile(str(path))
        if source.isEmpty() or not source.isLocalFile():
            self._record_load_failure(
                PlaybackErrorCode.INVALID_ITEM,
                "The resolved playback path could not become a local URL.",
            )
            return False

        if self._current_item is not None:
            self.currentItemAboutToChange.emit(
                self._current_item,
                self._position,
                self._load_generation,
            )
        self._load_generation += 1
        self._ended_generation = None
        self._expected_source = source
        self._player.stop()
        self._set_playback_state(PlaybackState.STOPPED)
        self._set_position(0)
        self._set_duration(0)
        self._set_seekable(False)
        self._set_current_item(item)
        self._set_media_status(PlaybackMediaStatus.LOADING)
        try:
            if self._player.source() == source:
                # Qt treats setSource(the_same_url) as a no-op. Clear only the
                # Qt source first so a distinct item for the same file reloads.
                self._player.setSource(QUrl())
            self._player.setSource(source)
        except Exception as exc:
            self._logger.exception(
                "QMediaPlayer rejected local item id=%r origin=%s",
                item.track_ref.canonical_key,
                item.track_ref.source.value,
            )
            self._rollback_failed_source()
            self._set_error(
                PlaybackErrorCode.RESOURCE_ERROR,
                "QMediaPlayer could not accept the local media source "
                f"({type(exc).__name__}).",
            )
            return False

        self._logger.info(
            "Loaded local media item id=%r origin=%s file=%r",
            item.track_ref.canonical_key,
            item.track_ref.source.value,
            path.name,
        )
        return True

    def _validate_local_media_path(self, value: Path) -> Path | None:
        try:
            path = value.expanduser().resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            self._record_load_failure(
                PlaybackErrorCode.INVALID_ITEM,
                "The local media path could not be normalized "
                f"({type(exc).__name__}).",
            )
            return None
        try:
            if not path.exists():
                self._record_load_failure(
                    PlaybackErrorCode.FILE_NOT_FOUND,
                    f"Local media file was not found: {path.name!r}.",
                )
                return None
            if not path.is_file():
                self._record_load_failure(
                    PlaybackErrorCode.NOT_A_FILE,
                    f"Local media target is not a regular file: {path.name!r}.",
                )
                return None
            with path.open("rb"):
                pass
        except PermissionError:
            self._record_load_failure(
                PlaybackErrorCode.ACCESS_DENIED,
                f"Local media file is not readable: {path.name!r}.",
            )
            return None
        except OSError as exc:
            self._record_load_failure(
                PlaybackErrorCode.FILE_UNAVAILABLE,
                "Local media file could not be opened "
                f"({type(exc).__name__}, file={path.name!r}).",
            )
            return None
        return path

    def _record_load_failure(
        self,
        code: PlaybackErrorCode,
        detail: str,
    ) -> None:
        self._set_error(code, detail)
        self._logger.warning(
            "Local media load rejected: code=%s detail=%s",
            code.value,
            detail,
        )

    def _rollback_failed_source(self) -> None:
        self._load_generation += 1
        self._ended_generation = None
        self._expected_source = QUrl()
        self._set_current_item(None)
        try:
            self._player.stop()
            self._player.setSource(QUrl())
        except Exception:
            self._logger.exception(
                "QMediaPlayer failed while rolling back a rejected source"
            )
        self._set_playback_state(PlaybackState.STOPPED)
        self._set_media_status(PlaybackMediaStatus.NO_MEDIA)
        self._set_position(0)
        self._set_duration(0)
        self._set_seekable(False)

    def play(self) -> bool:
        if not self.has_media:
            return False
        self._player.play()
        return True

    def pause(self) -> bool:
        if not self.has_media or self._playback_state is not PlaybackState.PLAYING:
            return False
        self._player.pause()
        return True

    def stop(self) -> bool:
        """Stop the current source, retain it, and explicitly reset to zero."""

        if not self.has_media:
            return False
        self._player.stop()
        self._player.setPosition(0)
        self._set_playback_state(PlaybackState.STOPPED)
        self._set_position(0)
        self.stopCompleted.emit(self._load_generation, self._position)
        return True

    def clear(self) -> bool:
        """Stop and remove the source, item, media state, and prior error."""

        had_state = self.has_media or self.has_error
        if self._current_item is not None:
            self.currentItemAboutToChange.emit(
                self._current_item,
                self._position,
                self._load_generation,
            )
        self._load_generation += 1
        self._ended_generation = None
        self._expected_source = QUrl()
        self._set_current_item(None)
        try:
            self._player.stop()
            self._player.setSource(QUrl())
        except Exception:
            self._logger.exception(
                "QMediaPlayer failed while clearing its source"
            )
        self._set_playback_state(PlaybackState.STOPPED)
        self._set_media_status(PlaybackMediaStatus.NO_MEDIA)
        self._set_position(0)
        self._set_duration(0)
        self._set_seekable(False)
        self._clear_error()
        return had_state

    @Slot(result=bool)
    def shutdown(self) -> bool:
        """Idempotently release the active Qt Multimedia source and output."""

        if self._shutdown:
            return False
        self._shutdown = True
        self._audio_device_refresh_timer.stop()
        self.clear()
        try:
            self._player.setAudioOutput(None)
        except Exception:
            self._logger.exception(
                "QMediaPlayer audio output release failed during shutdown"
            )
        self._logger.info("Playback resources released")
        return True

    def seek(self, milliseconds: int) -> bool:
        """Seek in milliseconds; reject unknown duration/non-seekable media."""

        if type(milliseconds) is not int:
            return False
        if (
            not self.has_media
            or not self._seekable
            or self._duration <= 0
        ):
            return False
        target = max(0, min(milliseconds, self._duration))
        self._player.setPosition(target)
        self._set_position(target)
        self.seekCompleted.emit(self._load_generation, target)
        return True

    def set_volume(self, value: float) -> float:
        effective = self._clamp_volume(value)
        self._audio_output.setVolume(effective)
        self._set_volume(effective)
        return effective

    def set_muted(self, muted: bool) -> bool:
        if type(muted) is not bool:
            raise TypeError("muted must be a bool")
        self._audio_output.setMuted(muted)
        self._set_muted(muted)
        return muted

    @staticmethod
    def _clamp_volume(value: object) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("volume must be a finite number")
        normalized = float(value)
        if not math.isfinite(normalized):
            raise ValueError("volume must be finite")
        return max(0.0, min(normalized, 1.0))

    def _on_playback_state_changed(self, state: object) -> None:
        mapped = _PLAYBACK_STATE_MAP.get(_qt_enum_value(state))
        if mapped is None:
            self._logger.warning(
                "Ignored unknown QMediaPlayer playback state: %r",
                state,
            )
            return
        if _qt_enum_value(self._player.playbackState()) != _qt_enum_value(state):
            self._logger.debug(
                "Ignored delayed QMediaPlayer playback-state event"
            )
            return
        if not self.has_media and mapped is not PlaybackState.STOPPED:
            self._logger.debug(
                "Ignored playback-state event after media was cleared"
            )
            return
        self._set_playback_state(mapped)

    def _on_media_status_changed(self, status: object) -> None:
        mapped = _MEDIA_STATUS_MAP.get(_qt_enum_value(status))
        if mapped is None:
            self._logger.warning(
                "Ignored unknown QMediaPlayer media status: %r",
                status,
            )
            return
        if not self._media_signal_matches_current(status):
            self._logger.debug(
                "Ignored delayed media-status event for a replaced source"
            )
            return
        self._set_media_status(mapped)
        if mapped is PlaybackMediaStatus.END_OF_MEDIA:
            self._report_media_end()

    def _media_signal_matches_current(self, status: object) -> bool:
        if _qt_enum_value(self._player.mediaStatus()) != _qt_enum_value(status):
            return False
        source = self._player.source()
        if self.has_media:
            return source == self._expected_source
        return (
            _qt_enum_value(status)
            == _qt_enum_value(QMediaPlayer.MediaStatus.NoMedia)
            and source.isEmpty()
            and self._expected_source.isEmpty()
        )

    def _report_media_end(self) -> None:
        item = self._current_item
        if item is None or self._ended_generation == self._load_generation:
            return
        self._ended_generation = self._load_generation
        self._logger.info(
            "Current media reached end id=%r origin=%s",
            item.track_ref.canonical_key,
            item.track_ref.source.value,
        )
        self.mediaEnded.emit(item)

    def _on_position_changed(self, position: int) -> None:
        value = max(0, int(position))
        if int(self._player.position()) != int(position):
            return
        if not self.has_media and value != 0:
            return
        if (
            self._ended_generation == self._load_generation
            and self._duration > 0
            and value < self._duration
        ):
            # Seeking away from the end starts another playback pass. Re-arm
            # the existing per-source EndOfMedia de-duplication without
            # loading a second media source.
            self._ended_generation = None
        self._set_position(value)

    def _on_duration_changed(self, duration: int) -> None:
        value = max(0, int(duration))
        if int(self._player.duration()) != int(duration):
            return
        if not self.has_media and value != 0:
            return
        self._set_duration(value)

    def _on_seekable_changed(self, seekable: bool) -> None:
        value = bool(seekable)
        if bool(self._player.isSeekable()) != value:
            return
        if not self.has_media and value:
            return
        self._set_seekable(value)

    def _on_error_occurred(
        self,
        qt_error: object,
        error_string: str,
    ) -> None:
        qt_value = _qt_enum_value(qt_error)
        if qt_value == _QT_NO_ERROR:
            self._clear_error()
            return
        if (
            not self.has_media
            or self._player.source() != self._expected_source
            or _qt_enum_value(self._player.error()) != qt_value
        ):
            self._logger.debug(
                "Ignored delayed QMediaPlayer error for a replaced source"
            )
            return
        code = _QT_ERROR_MAP.get(qt_value, PlaybackErrorCode.UNKNOWN_ERROR)
        raw_detail = (
            error_string.strip()
            if isinstance(error_string, str) and error_string.strip()
            else str(self._player.errorString()).strip()
        )
        detail = self._sanitize_technical_detail(
            raw_detail or "QMediaPlayer reported an unspecified error."
        )
        self._set_error(
            code,
            detail,
            media_generation=self._load_generation,
        )
        self._logger.error(
            "Qt Multimedia playback error: code=%s item=%r detail=%s",
            code.value,
            (
                self._current_item.track_ref.canonical_key
                if self._current_item
                else None
            ),
            detail,
        )

    def _sanitize_technical_detail(self, detail: str) -> str:
        item = self._current_item
        if item is None:
            return detail
        rendered = detail
        path = item.media_path
        for private_path in {
            str(path),
            path.as_posix(),
            str(path).replace("\\", "/"),
            str(path).replace("/", "\\"),
        }:
            if private_path:
                rendered = re.sub(
                    re.escape(private_path),
                    "<local-media>",
                    rendered,
                    flags=re.IGNORECASE,
                )
        return rendered

    def _on_volume_changed(self, volume: float) -> None:
        try:
            effective = self._clamp_volume(volume)
        except (TypeError, ValueError):
            self._logger.warning(
                "Ignored invalid QAudioOutput volume: %r",
                volume,
            )
            return
        self._set_volume(effective)

    def _on_muted_changed(self, muted: bool) -> None:
        self._set_muted(bool(muted))

    def _on_audio_outputs_changed(self) -> None:
        if self._shutdown:
            return
        self._audio_device_refresh_timer.start()

    def _apply_audio_outputs_changed(self) -> None:
        if self._shutdown:
            return
        if self._refresh_default_audio_output(initial=False):
            self._logger.info("System audio output device state changed")

    def _refresh_default_audio_output(self, *, initial: bool) -> bool:
        previous = (
            self._audio_device_state,
            self._audio_device_key,
            self._audio_device_description,
        )
        try:
            outputs = tuple(self._media_devices.audioOutputs())
            default_device = self._media_devices.defaultAudioOutput()
            available = bool(outputs) and not bool(default_device.isNull())
            current_device = self._audio_output.device()
            if self._device_key(current_device) != self._device_key(
                default_device
            ):
                self._audio_output.setDevice(default_device)
            self._set_audio_device(
                (
                    PlaybackAudioDeviceState.DEFAULT_AVAILABLE
                    if available
                    else PlaybackAudioDeviceState.NO_OUTPUT_DEVICE
                ),
                default_device if available else None,
            )
        except Exception:
            self._logger.exception(
                "Failed to refresh the system default audio output"
            )
            self._set_audio_device(
                PlaybackAudioDeviceState.NO_OUTPUT_DEVICE,
                None,
            )
            return previous != (
                self._audio_device_state,
                self._audio_device_key,
                self._audio_device_description,
            )

        changed = previous != (
            self._audio_device_state,
            self._audio_device_key,
            self._audio_device_description,
        )

        if available and (initial or changed):
            self._logger.info(
                "%s default audio output: %s",
                "Detected" if initial else "Selected",
                self._audio_device_description or "<unnamed>",
            )
        elif not available and (initial or changed):
            self._logger.warning("No default audio output device is available")
        return changed

    def _on_audio_output_device_changed(self) -> None:
        try:
            device = self._audio_output.device()
            available = not bool(device.isNull())
        except Exception:
            self._logger.exception(
                "Failed to inspect the active QAudioOutput device"
            )
            self._set_audio_device(
                PlaybackAudioDeviceState.NO_OUTPUT_DEVICE,
                None,
            )
            return
        self._set_audio_device(
            (
                PlaybackAudioDeviceState.DEFAULT_AVAILABLE
                if available
                else PlaybackAudioDeviceState.NO_OUTPUT_DEVICE
            ),
            device if available else None,
        )

    @staticmethod
    def _device_key(device: object | None) -> bytes | None:
        if device is None or bool(device.isNull()):
            return None
        identifier = device.id()
        if isinstance(identifier, bytes):
            return identifier
        try:
            return bytes(identifier)
        except (TypeError, ValueError):
            return str(identifier).encode("utf-8", errors="replace")

    @staticmethod
    def _device_description(device: object | None) -> str:
        if device is None or bool(device.isNull()):
            return ""
        return str(device.description())

    def _set_current_item(self, item: PlaybackItem | None) -> None:
        if item == self._current_item:
            return
        had_media = self.has_media
        self._current_item = item
        self.currentItemChanged.emit(item)
        if self.has_media != had_media:
            self.hasMediaChanged.emit(self.has_media)

    def _set_playback_state(self, state: PlaybackState) -> None:
        if state is self._playback_state:
            return
        self._playback_state = state
        self.playbackStateChanged.emit(state)

    def _set_media_status(self, status: PlaybackMediaStatus) -> None:
        if status is self._media_status:
            return
        self._media_status = status
        self.mediaStatusChanged.emit(status)

    def _set_position(self, position: int) -> None:
        value = max(0, int(position))
        if value == self._position:
            return
        self._position = value
        self.positionChanged.emit(value)

    def _set_duration(self, duration: int) -> None:
        value = max(0, int(duration))
        if value == self._duration:
            return
        self._duration = value
        self.durationChanged.emit(value)

    def _set_seekable(self, seekable: bool) -> None:
        value = bool(seekable)
        if value == self._seekable:
            return
        self._seekable = value
        self.seekableChanged.emit(value)

    def _set_volume(self, volume: float) -> None:
        if math.isclose(
            volume,
            self._volume,
            rel_tol=0.0,
            abs_tol=1e-6,
        ):
            return
        self._volume = volume
        self.volumeChanged.emit(volume)

    def _set_muted(self, muted: bool) -> None:
        if muted == self._muted:
            return
        self._muted = muted
        self.mutedChanged.emit(muted)

    def _set_error(
        self,
        code: PlaybackErrorCode,
        detail: str,
        *,
        media_generation: int | None = None,
    ) -> None:
        error = PlaybackError(code=code, technical_detail=detail)
        if (
            error == self._error
            and media_generation == self._error_generation
        ):
            return
        had_error = self.has_error
        self._error = error
        self._error_generation = media_generation
        self.errorChanged.emit(error)
        if self.has_error != had_error:
            self.hasErrorChanged.emit(self.has_error)

    def _clear_error(self) -> None:
        if self._error is None:
            return
        self._error = None
        self._error_generation = None
        self.errorChanged.emit(None)
        self.hasErrorChanged.emit(False)

    def _set_audio_device(
        self,
        state: PlaybackAudioDeviceState,
        device: object | None,
    ) -> None:
        key = self._device_key(device)
        description = self._device_description(device)
        state_changed = state is not self._audio_device_state
        device_changed = (
            key != self._audio_device_key
            or description != self._audio_device_description
        )
        self._audio_device_state = state
        self._audio_device_key = key
        self._audio_device_description = description
        if state_changed:
            self.audioDeviceStateChanged.emit(state)
        if device_changed:
            self.audioOutputDeviceChanged.emit()
