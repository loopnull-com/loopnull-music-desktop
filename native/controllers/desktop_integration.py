from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from native.controllers.external_input import ExternalInputController
from native.core.config import (
    ApplicationSettings,
    CloseBehavior,
    SettingsWriter,
    with_close_behavior,
    write_application_settings_atomically,
)
from native.core.ipc_protocol import (
    ACTIVATE_COMMAND,
    OPEN_FILES_COMMAND,
    PROTOCOL_VERSION,
    ActivationRequest,
)
from native.domain.external_input import ExternalInputOrigin
from native.domain.playback import PlaybackState


class TrayAdapter(Protocol):
    @property
    def available(self) -> bool: ...

    def bind_callbacks(
        self,
        *,
        show_window: Callable[[], None],
        previous: Callable[[], None],
        toggle_play_pause: Callable[[], None],
        next_track: Callable[[], None],
        quit_application: Callable[[], None],
    ) -> None: ...

    def set_play_pause_text(self, text: str) -> None: ...

    def set_action_enabled(
        self,
        *,
        previous: bool,
        play_pause: bool,
        next_track: bool,
    ) -> None: ...

    def show(self) -> None: ...

    def shutdown(self) -> None: ...


class QtSystemTrayAdapter(QObject):
    """Own exactly one native QSystemTrayIcon and its native context menu."""

    def __init__(
        self,
        icon: QIcon,
        *,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._available = bool(QSystemTrayIcon.isSystemTrayAvailable())
        self._callbacks_bound = False
        self._shutdown = False
        self._tray: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._show_action: QAction | None = None
        self._previous_action: QAction | None = None
        self._play_pause_action: QAction | None = None
        self._next_action: QAction | None = None
        self._quit_action: QAction | None = None
        self._show_window_callback: Callable[[], None] | None = None
        if not self._available:
            return

        menu = QMenu()
        show_action = QAction("显示 LoopNull Music", menu)
        previous_action = QAction("上一首", menu)
        play_pause_action = QAction("播放", menu)
        next_action = QAction("下一首", menu)
        quit_action = QAction("退出", menu)
        menu.addAction(show_action)
        menu.addSeparator()
        menu.addAction(previous_action)
        menu.addAction(play_pause_action)
        menu.addAction(next_action)
        menu.addSeparator()
        menu.addAction(quit_action)

        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("LoopNull Music")
        tray.setContextMenu(menu)
        self._tray = tray
        self._menu = menu
        self._show_action = show_action
        self._previous_action = previous_action
        self._play_pause_action = play_pause_action
        self._next_action = next_action
        self._quit_action = quit_action

    @property
    def available(self) -> bool:
        return self._available and not self._shutdown

    @property
    def tray_icon(self) -> QSystemTrayIcon | None:
        return self._tray

    def bind_callbacks(
        self,
        *,
        show_window: Callable[[], None],
        previous: Callable[[], None],
        toggle_play_pause: Callable[[], None],
        next_track: Callable[[], None],
        quit_application: Callable[[], None],
    ) -> None:
        if not self.available or self._callbacks_bound:
            return
        self._callbacks_bound = True
        self._show_window_callback = show_window
        assert self._show_action is not None
        assert self._previous_action is not None
        assert self._play_pause_action is not None
        assert self._next_action is not None
        assert self._quit_action is not None
        assert self._tray is not None
        self._show_action.triggered.connect(
            lambda unused_checked=False: show_window()
        )
        self._previous_action.triggered.connect(
            lambda unused_checked=False: previous()
        )
        self._play_pause_action.triggered.connect(
            lambda unused_checked=False: toggle_play_pause()
        )
        self._next_action.triggered.connect(
            lambda unused_checked=False: next_track()
        )
        self._quit_action.triggered.connect(
            lambda unused_checked=False: quit_application()
        )
        self._tray.activated.connect(self._on_activated)

    @Slot(object)
    def _on_activated(self, reason: object) -> None:
        if (
            reason == QSystemTrayIcon.ActivationReason.Trigger
            and self._show_window_callback is not None
        ):
            self._show_window_callback()

    def set_play_pause_text(self, text: str) -> None:
        if self._play_pause_action is not None:
            self._play_pause_action.setText(text)

    def set_action_enabled(
        self,
        *,
        previous: bool,
        play_pause: bool,
        next_track: bool,
    ) -> None:
        if self._previous_action is not None:
            self._previous_action.setEnabled(previous)
        if self._play_pause_action is not None:
            self._play_pause_action.setEnabled(play_pause)
        if self._next_action is not None:
            self._next_action.setEnabled(next_track)

    def show(self) -> None:
        if self.available and self._tray is not None:
            self._tray.show()

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        if self._tray is not None:
            self._tray.hide()
            self._tray.setContextMenu(None)
            self._tray.deleteLater()
            self._tray = None
        if self._menu is not None:
            self._menu.deleteLater()
            self._menu = None


TrayAdapterFactory = Callable[[QIcon, QObject], TrayAdapter]


class DesktopIntegrationController(QObject):
    """Coordinate tray, close behavior, explicit file open, and real exit."""

    closeBehaviorChanged = Signal()
    quittingChanged = Signal()
    settingsError = Signal(str)

    def __init__(
        self,
        application: QApplication,
        *,
        settings_path: Path,
        settings: ApplicationSettings,
        application_icon: QIcon,
        external_input_controller: ExternalInputController,
        playback_item_factory: Any,
        playback_service: Any,
        queue_service: Any,
        queue_coordinator: Any,
        window_state_service: Any,
        import_controller: Any,
        settings_writer: SettingsWriter = write_application_settings_atomically,
        tray_adapter_factory: TrayAdapterFactory | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(application, QObject):
            raise TypeError("application must be a Qt application object")
        if not isinstance(settings_path, Path) or not settings_path.is_absolute():
            raise ValueError("settings_path must be an absolute Path")
        if not isinstance(settings, ApplicationSettings):
            raise TypeError("settings must be ApplicationSettings")
        if not isinstance(external_input_controller, ExternalInputController):
            raise TypeError(
                "external_input_controller must be ExternalInputController"
            )
        super().__init__(parent)
        self._application = application
        self._settings_path = settings_path
        self._settings = settings
        self._settings_writer = settings_writer
        self._external_input = external_input_controller
        self._item_factory = playback_item_factory
        self._playback = playback_service
        self._queue = queue_service
        self._queue_coordinator = queue_coordinator
        self._window_state = window_state_service
        self._import_controller = import_controller
        self._logger = logger or logging.getLogger(__name__)
        self._window: Any | None = None
        self._quitting = False
        self._shutdown = False
        self._tray_unavailable_close_logged = False

        factory = tray_adapter_factory or (
            lambda icon, owner: QtSystemTrayAdapter(icon, parent=owner)
        )
        try:
            self._tray = factory(application_icon, self)
        except Exception:
            self._logger.exception("System tray initialization failed")
            self._tray = _UnavailableTrayAdapter()
        if self._tray.available:
            self._tray.bind_callbacks(
                show_window=self.restore_window,
                previous=self._previous,
                toggle_play_pause=self._toggle_play_pause,
                next_track=self._next,
                quit_application=self.requestQuit,
            )
            self._connect_playback_signals()
            self._sync_tray_state()
            self._tray.show()
            self._logger.info("Windows system tray integration initialized")
        else:
            self._logger.warning(
                "System tray is unavailable; close-to-tray will safely fall "
                "back to the normal exit path"
            )

    @property
    def tray_adapter(self) -> TrayAdapter:
        return self._tray

    def get_close_behavior(self) -> str:
        return self._settings.desktop.close_behavior.value

    closeBehavior = Property(
        str,
        get_close_behavior,
        notify=closeBehaviorChanged,
        final=True,
    )

    def get_tray_available(self) -> bool:
        return self._tray.available

    trayAvailable = Property(bool, get_tray_available, constant=True)

    def get_quitting(self) -> bool:
        return self._quitting

    quitting = Property(bool, get_quitting, notify=quittingChanged, final=True)

    def bind_window(self, window: Any) -> None:
        if self._window is not None and self._window is not window:
            raise RuntimeError("desktop integration is already bound to a window")
        if window is None:
            raise ValueError("window must not be None")
        self._window = window

    @Slot(str, result=bool)
    def setCloseBehavior(self, value: str) -> bool:
        try:
            updated = with_close_behavior(self._settings, value)
        except (TypeError, ValueError):
            return False
        if updated.desktop == self._settings.desktop:
            return True
        try:
            self._settings_writer(self._settings_path, updated)
        except Exception:
            self._logger.exception("Close behavior setting could not be saved")
            self.settingsError.emit("关闭行为未能保存，请检查应用数据目录。")
            return False
        self._settings = updated
        self.closeBehaviorChanged.emit()
        self._logger.info(
            "Desktop close behavior changed to %s",
            updated.desktop.close_behavior.value,
        )
        return True

    @Slot(result=bool)
    def handleWindowClose(self) -> bool:
        """Return True only when the QML close event must be rejected."""

        if self._quitting:
            return False
        if self._settings.desktop.close_behavior is CloseBehavior.EXIT:
            if not self._import_controller.get_has_active_task():
                self.prepareForExit()
            return False
        if not self._tray.available:
            if not self._tray_unavailable_close_logged:
                self._tray_unavailable_close_logged = True
                self._logger.warning(
                    "Close-to-tray was requested without an available tray; "
                    "continuing through the normal exit path"
                )
            if not self._import_controller.get_has_active_task():
                self.prepareForExit()
            return False
        if self._window is None:
            return False
        try:
            self._window_state.flush()
        except Exception:
            self._logger.exception(
                "Window state flush failed before hiding to the tray"
            )
        self._window.hide()
        self._logger.info("Main window hidden to the system tray")
        return True

    @Slot()
    def prepareForExit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self.quittingChanged.emit()
        self._logger.info("Application exit requested")

    @Slot()
    def requestQuit(self) -> None:
        if self._quitting:
            return
        self.prepareForExit()
        if self._import_controller.get_has_active_task():
            self._import_controller.cancelAndExit()
            return
        if self._window is not None:
            self._window.close()
        else:
            self._application.quit()

    @Slot()
    def restore_window(self) -> None:
        if self._shutdown or self._window is None:
            return
        restored = self._window_state.restore_and_activate(self._window)
        if restored:
            self._logger.info("Main window restore and activation requested")

    def process_startup_open_files(
        self,
        paths: Sequence[str],
        *,
        working_directory: str | Path,
    ) -> int:
        return self._open_files(
            paths,
            working_directory=working_directory,
            origin=ExternalInputOrigin.SHELL_OPEN,
        )

    def process_activation_request(self, request: ActivationRequest) -> None:
        if not isinstance(request, ActivationRequest):
            raise TypeError("request must be ActivationRequest")
        if request.protocol_version != PROTOCOL_VERSION:
            raise ValueError("request protocol version is unsupported")
        if request.command == ACTIVATE_COMMAND:
            self._external_input.process_ipc_request(request)
            return
        if request.command != OPEN_FILES_COMMAND:
            raise ValueError("request command is unsupported")
        self._open_files(
            request.arguments,
            working_directory=request.working_directory,
            origin=ExternalInputOrigin.IPC_OPEN_FILES,
        )

    def _open_files(
        self,
        paths: Sequence[str],
        *,
        working_directory: str | Path,
        origin: ExternalInputOrigin,
    ) -> int:
        identities = self._external_input.process_explicit_open_files(
            paths,
            working_directory=working_directory,
            origin=origin,
        )
        items = []
        for identity in identities:
            try:
                items.append(self._item_factory.from_temporary_song(identity))
            except Exception:
                self._logger.exception(
                    "Temporary shell-open item could not be adapted: id=%r",
                    identity,
                )
        if not items:
            return 0
        entries = self._queue.replace_all(items)
        if not entries:
            return 0
        started = self._queue_coordinator.play_entry(entries[0].entry_id)
        if not started:
            self._logger.warning(
                "Explicit file-open queue was created, but playback did not start"
            )
        self._logger.info(
            "Explicit file-open request accepted %s playable item(s)",
            len(entries),
        )
        return len(entries)

    def _connect_playback_signals(self) -> None:
        self._playback.playbackStateChanged.connect(self._sync_tray_state)
        self._playback.hasMediaChanged.connect(self._sync_tray_state)
        self._queue_coordinator.navigationAvailabilityChanged.connect(
            self._sync_tray_state
        )

    @Slot()
    @Slot(object)
    @Slot(bool)
    @Slot(bool, bool)
    def _sync_tray_state(self, *unused: object) -> None:
        if not self._tray.available:
            return
        playing = self._playback.playback_state is PlaybackState.PLAYING
        self._tray.set_play_pause_text("暂停" if playing else "播放")
        self._tray.set_action_enabled(
            previous=bool(self._queue_coordinator.can_go_previous),
            play_pause=bool(self._playback.has_media),
            next_track=bool(self._queue_coordinator.can_go_next),
        )

    def _previous(self) -> None:
        self._queue_coordinator.previous()

    def _next(self) -> None:
        self._queue_coordinator.next()

    def _toggle_play_pause(self) -> None:
        if self._playback.playback_state is PlaybackState.PLAYING:
            self._playback.pause()
        elif self._playback.has_media:
            self._playback.play()

    @Slot()
    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        self.prepareForExit()
        self._tray.shutdown()
        self._logger.info("Windows desktop integration shutdown completed")


class _UnavailableTrayAdapter:
    @property
    def available(self) -> bool:
        return False

    def bind_callbacks(self, **unused: object) -> None:
        return None

    def set_play_pause_text(self, text: str) -> None:
        return None

    def set_action_enabled(self, **unused: object) -> None:
        return None

    def show(self) -> None:
        return None

    def shutdown(self) -> None:
        return None
