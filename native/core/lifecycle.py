from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Final

from .ipc_protocol import ActivationRequest

DEFAULT_PENDING_ACTIVATION_LIMIT: Final = 32


class WindowActivator:
    """Apply Qt's supported best-effort foreground activation sequence."""

    def __init__(
        self,
        *,
        restore_callback: Callable[[Any], None] | None = None,
    ) -> None:
        self._restore_callback = restore_callback

    def activate(self, window: Any) -> None:
        if self._restore_callback is not None:
            self._restore_callback(window)
            return
        is_visible = getattr(window, "isVisible", None)
        if callable(is_visible) and not is_visible():
            window.show()

        minimized = False
        is_minimized = getattr(window, "isMinimized", None)
        if callable(is_minimized):
            minimized = bool(is_minimized())
        else:
            visibility = getattr(window, "visibility", None)
            if callable(visibility):
                try:
                    from PySide6.QtGui import QWindow

                    minimized = (
                        visibility() == QWindow.Visibility.Minimized
                    )
                except (ImportError, RuntimeError):
                    minimized = False
        if minimized:
            window.showNormal()

        window.raise_()
        window.requestActivate()


class ApplicationLifecycle:
    """Bind the formal window, queue activation requests, and shut down once."""

    def __init__(
        self,
        *,
        activator: WindowActivator | None = None,
        activation_callback: Callable[[ActivationRequest], None] | None = None,
        pending_limit: int = DEFAULT_PENDING_ACTIVATION_LIMIT,
        logger: logging.Logger | None = None,
    ) -> None:
        if pending_limit <= 0:
            raise ValueError("pending_limit must be positive")
        self._activator = activator or WindowActivator()
        self._activation_callback = activation_callback
        self._pending_limit = pending_limit
        self._logger = logger or logging.getLogger("loopnull_music.lifecycle")
        self._window: Any | None = None
        self._pending: list[ActivationRequest] = []
        self._activation_count = 0
        self._shutdown = False

    @property
    def window(self) -> Any | None:
        return self._window

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def activation_count(self) -> int:
        return self._activation_count

    @property
    def is_shutdown(self) -> bool:
        return self._shutdown

    def bind_window(self, window: Any) -> None:
        if self._shutdown:
            raise RuntimeError("Cannot bind a window after lifecycle shutdown")
        if window is None:
            raise ValueError("The formal root window must not be None")
        if self._window is not None and self._window is not window:
            raise RuntimeError("The lifecycle is already bound to another window")
        self._window = window
        pending, self._pending = self._pending, []
        for request in pending:
            self._process_request(request)

    def handle_activation_request(self, request: ActivationRequest) -> bool:
        if self._shutdown:
            return False
        if self._window is None:
            if len(self._pending) >= self._pending_limit:
                self._logger.warning(
                    "Activation request rejected because the startup backlog "
                    "reached %s entries",
                    self._pending_limit,
                )
                return False
            self._pending.append(request)
            self._logger.info(
                "Activation request queued while the formal window is not ready "
                "(arguments=%s, pending=%s)",
                len(request.arguments),
                len(self._pending),
            )
            return True
        self._process_request(request)
        return True

    def _process_request(self, request: ActivationRequest) -> None:
        if self._window is None:
            raise RuntimeError("Cannot process activation without a bound window")
        self._activation_count += 1
        self._logger.info(
            "Activating the formal window for request with %s argument(s)",
            len(request.arguments),
        )
        self._logger.debug(
            "Activation request received arguments=%r; working_directory=%r",
            request.arguments,
            request.working_directory,
        )
        if self._activation_callback is not None:
            self._activation_callback(request)
        self._activator.activate(self._window)
        self._logger.info("Formal window activation requested")
        set_property = getattr(self._window, "setProperty", None)
        if callable(set_property):
            set_property("activationCount", self._activation_count)
            set_property(
                "lastActivationArgumentCount",
                len(request.arguments),
            )

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self._shutdown = True
        self._pending.clear()
        self._window = None
        self._logger.info("Application lifecycle shutdown completed")
