from __future__ import annotations

import logging
from typing import Final

from PySide6.QtCore import QObject, Property, Signal, Slot

from native.services.application_window_state import (
    ApplicationWindowStateService,
)


FORMAL_NAVIGATION_KEYS: Final[tuple[str, ...]] = (
    "home",
    "all_songs",
    "user_library",
    "temporary",
    "favorites",
    "recent",
    "settings",
)
FORMAL_NAVIGATION_KEY_SET: Final[frozenset[str]] = frozenset(
    FORMAL_NAVIGATION_KEYS
)
DEFAULT_NAVIGATION_KEY: Final = "home"


class NavigationController(QObject):
    """Own only formal page identity and last-view persistence."""

    currentKeyChanged = Signal()
    navigationError = Signal(str, str)

    def __init__(
        self,
        window_state_service: ApplicationWindowStateService,
        *,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(
            window_state_service,
            ApplicationWindowStateService,
        ):
            raise TypeError(
                "window_state_service must be ApplicationWindowStateService"
            )
        super().__init__(parent)
        self._window_state_service = window_state_service
        self._logger = logger or logging.getLogger(__name__)
        self._current_key = DEFAULT_NAVIGATION_KEY
        window_state_service.stateError.connect(self._on_state_error)

    @property
    def window_state_service(self) -> ApplicationWindowStateService:
        return self._window_state_service

    @staticmethod
    def resolve_key(key: object) -> str:
        return (
            key
            if isinstance(key, str) and key in FORMAL_NAVIGATION_KEY_SET
            else DEFAULT_NAVIGATION_KEY
        )

    def get_current_key(self) -> str:
        return self._current_key

    currentKey = Property(
        str,
        get_current_key,
        notify=currentKeyChanged,
        final=True,
    )

    @Slot(result="QStringList")
    def navigationKeys(self) -> list[str]:
        return list(FORMAL_NAVIGATION_KEYS)

    def restore_from_last_view(self) -> str:
        """Restore without scheduling a write or touching any business state."""

        try:
            restored = self._window_state_service.get_last_view_key()
        except Exception as exc:
            self._logger.exception(
                "Formal navigation restore failed; falling back to home",
                exc_info=exc,
            )
            self.navigationError.emit(
                "NavigationRestoreError",
                "无法恢复上次页面，已显示首页。",
            )
            restored = None
        resolved = self.resolve_key(restored)
        self._set_current_key(resolved)
        return resolved

    @Slot(str, result=bool)
    def navigate(self, key: str) -> bool:
        resolved = self.resolve_key(key)
        if resolved == self._current_key:
            return False
        self._set_current_key(resolved)
        try:
            self._window_state_service.set_last_view_key(resolved)
        except Exception as exc:
            self._logger.exception(
                "Formal navigation changed but last-view scheduling failed",
                exc_info=exc,
            )
            self.navigationError.emit(
                "NavigationSaveError",
                "页面已切换，但无法保存当前页面。",
            )
        return True

    def _set_current_key(self, key: str) -> None:
        if key == self._current_key:
            return
        self._current_key = key
        self.currentKeyChanged.emit()

    @Slot(str, str)
    def _on_state_error(self, code: str, unused_message: str) -> None:
        if "Save" in code or "Write" in code:
            message = "页面仍可切换，但当前页面或窗口状态无法保存。"
        else:
            message = "无法恢复上次页面或窗口状态，已使用安全默认值。"
        self.navigationError.emit(code, message)
