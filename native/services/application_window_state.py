from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QObject,
    Qt,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QGuiApplication

from native.core.config import WindowSettings
from native.core.errors import UserStateError, UserStateSchemaError
from native.domain.window_state import (
    ApplicationWindowState,
    LogicalRect,
    SafeWindowPlacement,
    ScreenGeometry,
    WINDOW_STATE_INTEGER_LIMIT,
    constrain_window_geometry,
    validate_last_view_key,
)
from native.repositories.user_state import UserStateRepository, format_utc_timestamp


WINDOW_STATE_SAVE_DEBOUNCE_MS: Final = 500

UtcClock = Callable[[], datetime]
TimerFactory = Callable[[QObject], QObject]
ScreenProvider = Callable[[], tuple[ScreenGeometry, ...]]


class ApplicationWindowStateService(QObject):
    """Restore, observe, and persist the primary formal application window."""

    stateError = Signal(str, str)

    def __init__(
        self,
        repository: UserStateRepository,
        window_settings: WindowSettings,
        *,
        utc_clock: UtcClock | None = None,
        timer_factory: TimerFactory | None = None,
        screen_provider: ScreenProvider | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        application = QCoreApplication.instance()
        if application is None or QThread.currentThread() != application.thread():
            raise RuntimeError(
                "ApplicationWindowStateService must be created on the Qt "
                "application thread"
            )
        if not isinstance(repository, UserStateRepository):
            raise TypeError("repository must be UserStateRepository")
        if not repository.initialized:
            raise UserStateSchemaError(
                "The user-state repository must be initialized explicitly."
            )
        if not isinstance(window_settings, WindowSettings):
            raise TypeError("window_settings must be WindowSettings")
        if utc_clock is not None and not callable(utc_clock):
            raise TypeError("utc_clock must be callable or None")
        if timer_factory is not None and not callable(timer_factory):
            raise TypeError("timer_factory must be callable or None")
        if screen_provider is not None and not callable(screen_provider):
            raise TypeError("screen_provider must be callable or None")

        super().__init__(parent)
        self._repository = repository
        self._settings = window_settings
        self._utc_clock = utc_clock or (lambda: datetime.now(UTC))
        self._screen_provider = screen_provider or _qt_screen_geometries
        self._logger = logger or logging.getLogger(__name__)
        self._window: Any | None = None
        self._restoring = False
        self._saving_enabled = False
        self._bound = False
        self._close_flush_completed = False
        self._last_valid_normal_geometry: LogicalRect | None = None
        self._last_non_minimized_maximized = window_settings.start_maximized
        self._normal_state_transition_pending = False
        self._current_screen_name: str | None = None
        self._last_view_key: str | None = None

        factory = timer_factory or QTimer
        self._debounce_timer = factory(self)
        required_timer_members = (
            "isActive",
            "setInterval",
            "setSingleShot",
            "start",
            "stop",
            "timeout",
        )
        if not isinstance(self._debounce_timer, QObject) or any(
            not hasattr(self._debounce_timer, member)
            for member in required_timer_members
        ):
            raise TypeError("timer_factory must return a QTimer-compatible QObject")
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(WINDOW_STATE_SAVE_DEBOUNCE_MS)
        self._debounce_timer.timeout.connect(self._on_debounce_timeout)

    @property
    def repository(self) -> UserStateRepository:
        return self._repository

    @property
    def window_settings(self) -> WindowSettings:
        return self._settings

    @property
    def window(self) -> Any | None:
        return self._window

    @property
    def saving_enabled(self) -> bool:
        return self._saving_enabled

    @property
    def last_valid_normal_geometry(self) -> LogicalRect | None:
        return self._last_valid_normal_geometry

    def get_last_view_key(self) -> str | None:
        return self._last_view_key

    def set_last_view_key(self, key: str | None) -> None:
        validated = validate_last_view_key(key)
        if validated == self._last_view_key:
            return
        self._last_view_key = validated
        self._schedule_save()

    def bind_and_restore(self, window: Any) -> bool:
        """Bind once, restore before first show, then enable observation."""

        if self._bound:
            if self._window is window:
                return False
            raise RuntimeError("The window-state service is already bound")
        try:
            self._validate_window(window)
        except (TypeError, ValueError) as exc:
            self._report_restore_failure(exc)
            return False

        self._window = window
        self._restoring = True
        loaded: ApplicationWindowState | None = None
        durable_state_valid = True
        try:
            loaded = self._repository.load_application_window_state()
        except Exception as exc:
            durable_state_valid = False
            self._report_restore_failure(exc)

        try:
            screens = self._screen_provider()
            if not isinstance(screens, tuple):
                raise TypeError("screen_provider must return a tuple")
            if loaded is None or not durable_state_valid:
                placement = self._default_placement(screens)
                maximize = self._settings.start_maximized
                last_view_key = None
            else:
                placement = constrain_window_geometry(
                    LogicalRect(
                        loaded.normal_x,
                        loaded.normal_y,
                        loaded.normal_width,
                        loaded.normal_height,
                    ),
                    screens,
                    minimum_width=self._settings.minimum_width,
                    minimum_height=self._settings.minimum_height,
                    saved_screen_name=loaded.screen_name,
                )
                maximize = loaded.is_maximized
                last_view_key = loaded.last_view_key

            if placement is None:
                self._apply_without_screen(window, maximize=maximize)
                self._saving_enabled = False
                self._report_nonfatal(
                    "ApplicationWindowScreenUnavailable",
                    "No usable screen geometry is available; window state was "
                    "not changed.",
                )
            else:
                self._apply_placement(window, placement, maximize=maximize)
                self._saving_enabled = durable_state_valid
            self._last_view_key = last_view_key
        except Exception as exc:
            self._saving_enabled = False
            self._report_restore_failure(exc)
            try:
                self._apply_without_screen(
                    window,
                    maximize=self._settings.start_maximized,
                )
            except Exception as fallback_error:
                self._report_restore_failure(fallback_error)
        finally:
            self._restoring = False

        self._connect_window(window)
        self._bound = True
        return self._saving_enabled

    def build_snapshot(self) -> ApplicationWindowState:
        if self._window is None or self._last_valid_normal_geometry is None:
            raise RuntimeError("The formal window does not have a normal geometry")
        if (
            self._is_runtime_normal()
            and not self._normal_state_transition_pending
        ):
            self._capture_normal_geometry()
        geometry = self._last_valid_normal_geometry
        if geometry is None:
            raise RuntimeError("The formal window does not have a normal geometry")
        return ApplicationWindowState(
            normal_x=geometry.x,
            normal_y=geometry.y,
            normal_width=geometry.width,
            normal_height=geometry.height,
            is_maximized=self._maximized_for_snapshot(),
            screen_name=self._window_screen_name() or self._current_screen_name,
            last_view_key=self._last_view_key,
            updated_at_utc=format_utc_timestamp(self._utc_clock()),
        )

    @Slot(result=bool)
    def flush(self) -> bool:
        """Cancel debounce and synchronously save the latest final geometry."""

        self._debounce_timer.stop()
        if self._close_flush_completed:
            return True
        if not self._saving_enabled:
            return False
        return self._save_current_state(operation="flush")

    @Slot(result=bool)
    def restore_and_activate(self, window: Any | None = None) -> bool:
        """Restore the bound window without rebuilding it, then request focus."""

        target = self._window if window is None else window
        if target is None or target is not self._window:
            return False
        try:
            restore_maximized = self._maximized_for_snapshot()
            placement = None
            if self._last_valid_normal_geometry is not None:
                screens = self._screen_provider()
                if not isinstance(screens, tuple):
                    raise TypeError("screen_provider must return a tuple")
                placement = constrain_window_geometry(
                    self._last_valid_normal_geometry,
                    screens,
                    minimum_width=self._settings.minimum_width,
                    minimum_height=self._settings.minimum_height,
                    saved_screen_name=(
                        self._window_screen_name() or self._current_screen_name
                    ),
                )
            self._restoring = True
            try:
                if placement is not None:
                    self._last_valid_normal_geometry = placement.geometry
                    self._current_screen_name = placement.screen_name
                    target.setGeometry(*placement.geometry.as_tuple())
                if restore_maximized:
                    target.showMaximized()
                else:
                    show_normal = getattr(target, "showNormal", None)
                    if callable(show_normal):
                        show_normal()
                    else:
                        target.show()
            finally:
                self._restoring = False
            target.raise_()
            target.requestActivate()
            return True
        except Exception as exc:
            self._report_nonfatal(
                "ApplicationWindowActivationError",
                "The application window could not be restored and activated.",
                error=exc,
            )
            try:
                target.show()
                target.raise_()
                target.requestActivate()
                return True
            except Exception as fallback_error:
                self._report_nonfatal(
                    "ApplicationWindowActivationFallbackError",
                    "The application window fallback activation failed.",
                    error=fallback_error,
                )
                return False

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self._window and event.type() == QEvent.Type.Close:
            if self.flush():
                self._close_flush_completed = True
        return False

    @Slot()
    def _on_debounce_timeout(self) -> None:
        self._capture_deferred_normal_geometry()
        self._save_current_state(operation="debounced_save")

    @Slot()
    def _on_window_geometry_changed(self, *unused: object) -> None:
        if self._restoring or not self._saving_enabled:
            return
        self._schedule_save()

    @Slot(object)
    def _on_window_state_changed(self, *unused: object) -> None:
        if self._restoring or self._window is None:
            return
        if self._call_window_bool("isFullScreen"):
            self._normal_state_transition_pending = False
        elif self._call_window_bool("isMinimized"):
            self._normal_state_transition_pending = False
        elif self._call_window_bool("isMaximized"):
            self._last_non_minimized_maximized = True
            self._normal_state_transition_pending = False
        else:
            self._last_non_minimized_maximized = False
            self._normal_state_transition_pending = True
        self._schedule_save()

    @Slot(object)
    def _on_screen_changed(self, *unused: object) -> None:
        if self._restoring or self._window is None:
            return
        self._current_screen_name = self._window_screen_name()
        self._schedule_save()

    def _capture_deferred_normal_geometry(self) -> None:
        """Capture only after state and geometry signals have settled."""

        if not self._is_runtime_normal():
            return
        self._normal_state_transition_pending = False
        self._ensure_current_window_visible()
        self._capture_normal_geometry()

    def _schedule_save(self) -> None:
        if self._saving_enabled and not self._restoring:
            self._close_flush_completed = False
            self._debounce_timer.start()

    def _save_current_state(self, *, operation: str) -> bool:
        try:
            self._repository.save_application_window_state(self.build_snapshot())
            return True
        except Exception as exc:
            self._logger.exception(
                "Application window state %s failed",
                operation,
                exc_info=exc,
            )
            code = (
                type(exc).__name__
                if isinstance(exc, (UserStateError, TypeError, ValueError))
                else "ApplicationWindowStateSaveError"
            )
            self.stateError.emit(
                code,
                "The application window state could not be saved.",
            )
            return False

    def _default_placement(
        self,
        screens: tuple[ScreenGeometry, ...],
    ) -> SafeWindowPlacement | None:
        if not screens:
            return None
        target = next((screen for screen in screens if screen.is_primary), screens[0])
        available = target.available
        width = max(self._settings.minimum_width, self._settings.width)
        height = max(self._settings.minimum_height, self._settings.height)
        centered = LogicalRect(
            available.x + (available.width - width) // 2,
            available.y + (available.height - height) // 2,
            width,
            height,
        )
        return constrain_window_geometry(
            centered,
            screens,
            minimum_width=self._settings.minimum_width,
            minimum_height=self._settings.minimum_height,
            saved_screen_name=target.name or None,
        )

    def _apply_placement(
        self,
        window: Any,
        placement: SafeWindowPlacement,
        *,
        maximize: bool,
    ) -> None:
        geometry = placement.geometry
        window.setGeometry(*geometry.as_tuple())
        self._last_valid_normal_geometry = geometry
        self._current_screen_name = placement.screen_name
        self._last_non_minimized_maximized = maximize
        if maximize:
            window.showMaximized()
        else:
            window.show()

    def _apply_without_screen(self, window: Any, *, maximize: bool) -> None:
        window.resize(self._settings.width, self._settings.height)
        geometry = self._geometry_from_window(window)
        if geometry is not None:
            self._last_valid_normal_geometry = geometry
        self._last_non_minimized_maximized = maximize
        if maximize:
            window.showMaximized()
        else:
            window.show()

    def _ensure_current_window_visible(self) -> None:
        if self._window is None or self._last_valid_normal_geometry is None:
            return
        if (
            not self._is_runtime_normal()
            or self._normal_state_transition_pending
        ):
            return
        try:
            screens = self._screen_provider()
            candidate = (
                self._geometry_from_window(self._window)
                if self._is_runtime_normal()
                else self._last_valid_normal_geometry
            )
            if candidate is None:
                return
            placement = constrain_window_geometry(
                candidate,
                screens,
                minimum_width=self._settings.minimum_width,
                minimum_height=self._settings.minimum_height,
                saved_screen_name=(
                    self._window_screen_name() or self._current_screen_name
                ),
            )
            if placement is None:
                return
            self._current_screen_name = placement.screen_name
            self._last_valid_normal_geometry = placement.geometry
            if self._is_runtime_normal() and placement.geometry != candidate:
                self._restoring = True
                try:
                    self._window.setGeometry(*placement.geometry.as_tuple())
                finally:
                    self._restoring = False
        except Exception as exc:
            self._report_nonfatal(
                "ApplicationWindowScreenChangeError",
                "The application window could not be constrained after a "
                "screen change.",
                error=exc,
            )

    def _capture_normal_geometry(self) -> None:
        if self._window is None:
            return
        if (
            not self._is_runtime_normal()
            or self._normal_state_transition_pending
        ):
            return
        geometry = self._geometry_from_window(self._window)
        if geometry is None:
            return
        if (
            geometry.width < self._settings.minimum_width
            or geometry.height < self._settings.minimum_height
        ):
            return
        if (
            abs(geometry.x) > WINDOW_STATE_INTEGER_LIMIT
            or abs(geometry.y) > WINDOW_STATE_INTEGER_LIMIT
            or geometry.width > WINDOW_STATE_INTEGER_LIMIT
            or geometry.height > WINDOW_STATE_INTEGER_LIMIT
        ):
            return
        self._last_valid_normal_geometry = geometry
        self._current_screen_name = (
            self._window_screen_name() or self._current_screen_name
        )

    def _maximized_for_snapshot(self) -> bool:
        if self._window is None:
            return self._last_non_minimized_maximized
        if self._call_window_bool("isFullScreen"):
            return False
        if self._call_window_bool("isMinimized"):
            return self._last_non_minimized_maximized
        maximized = self._call_window_bool("isMaximized")
        self._last_non_minimized_maximized = maximized
        return maximized

    def _is_runtime_normal(self) -> bool:
        return self._window is not None and not any(
            (
                self._call_window_bool("isMaximized"),
                self._call_window_bool("isMinimized"),
                self._call_window_bool("isFullScreen"),
            )
        )

    def _call_window_bool(self, member: str) -> bool:
        if self._window is None:
            return False
        direct = getattr(self._window, member, None)
        if callable(direct):
            return bool(direct())
        state_getter = getattr(self._window, "windowState", None)
        if not callable(state_getter):
            return False
        flag = {
            "isMaximized": Qt.WindowState.WindowMaximized,
            "isMinimized": Qt.WindowState.WindowMinimized,
            "isFullScreen": Qt.WindowState.WindowFullScreen,
        }[member]
        return bool(state_getter() & flag)

    def _window_screen_name(self) -> str | None:
        if self._window is None:
            return None
        screen = self._window.screen()
        if screen is None:
            return None
        name = screen.name()
        return name if isinstance(name, str) and name else None

    @staticmethod
    def _geometry_from_window(window: Any) -> LogicalRect | None:
        value = window.geometry()
        try:
            geometry = LogicalRect(
                int(value.x()),
                int(value.y()),
                int(value.width()),
                int(value.height()),
            )
        except (AttributeError, TypeError, ValueError):
            return None
        return geometry

    @staticmethod
    def _validate_window(window: Any) -> None:
        if not isinstance(window, QObject):
            raise TypeError("The formal root window must be a QObject")
        required_methods = (
            "geometry",
            "installEventFilter",
            "resize",
            "screen",
            "setGeometry",
            "show",
            "showMaximized",
        )
        missing_methods = tuple(
            member
            for member in required_methods
            if not callable(getattr(window, member, None))
        )
        has_state_api = callable(getattr(window, "windowState", None)) or all(
            callable(getattr(window, member, None))
            for member in ("isFullScreen", "isMaximized", "isMinimized")
        )
        required_signals = (
            "heightChanged",
            "screenChanged",
            "widthChanged",
            "windowStateChanged",
            "xChanged",
            "yChanged",
        )
        missing_signals = tuple(
            member
            for member in required_signals
            if not callable(getattr(getattr(window, member, None), "connect", None))
        )
        if missing_methods or missing_signals or not has_state_api:
            raise ValueError(
                "The formal root object does not provide the required window API"
            )

    def _connect_window(self, window: Any) -> None:
        window.xChanged.connect(self._on_window_geometry_changed)
        window.yChanged.connect(self._on_window_geometry_changed)
        window.widthChanged.connect(self._on_window_geometry_changed)
        window.heightChanged.connect(self._on_window_geometry_changed)
        window.windowStateChanged.connect(self._on_window_state_changed)
        window.screenChanged.connect(self._on_screen_changed)
        window.installEventFilter(self)

    def _report_restore_failure(self, error: Exception) -> None:
        self._logger.exception(
            "Application window state restore failed; durable state was preserved",
            exc_info=error,
        )
        code = (
            type(error).__name__
            if isinstance(error, (UserStateError, TypeError, ValueError))
            else "ApplicationWindowStateRestoreError"
        )
        self.stateError.emit(
            code,
            "The saved application window state is invalid and was not changed.",
        )

    def _report_nonfatal(
        self,
        code: str,
        message: str,
        *,
        error: Exception | None = None,
    ) -> None:
        if error is None:
            self._logger.warning("%s: %s", code, message)
        else:
            self._logger.warning("%s: %s", code, message, exc_info=error)
        self.stateError.emit(code, message)


def _qt_screen_geometries() -> tuple[ScreenGeometry, ...]:
    """Read current Qt logical screen coordinates only when explicitly called."""

    application = QGuiApplication.instance()
    if application is None:
        return ()
    primary = application.primaryScreen()
    values: list[ScreenGeometry] = []
    for screen in application.screens():
        available = screen.availableGeometry()
        if available.width() <= 0 or available.height() <= 0:
            continue
        values.append(
            ScreenGeometry(
                name=screen.name(),
                available=LogicalRect(
                    available.x(),
                    available.y(),
                    available.width(),
                    available.height(),
                ),
                is_primary=screen is primary,
            )
        )
    return tuple(values)
