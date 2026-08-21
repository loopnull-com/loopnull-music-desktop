from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal, Slot

from native.domain.media_identity import TrackRef
from native.models.favorite_status_adapter import FavoriteStatusAdapter
from native.services.user_state import UserStateService


class FavoriteActionAdapter(QObject):
    """Narrow QML command boundary for durable favorite mutations."""

    actionCompleted = Signal(str, bool, str)
    actionFailed = Signal(str, str)

    def __init__(
        self,
        service: UserStateService,
        status: FavoriteStatusAdapter,
        *,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(service, UserStateService):
            raise TypeError("service must be UserStateService")
        if not isinstance(status, FavoriteStatusAdapter):
            raise TypeError("status must be FavoriteStatusAdapter")
        super().__init__(parent)
        self._service = service
        self._status = status
        self._logger = logger or logging.getLogger(__name__)

    @property
    def service(self) -> UserStateService:
        return self._service

    @property
    def status(self) -> FavoriteStatusAdapter:
        return self._status

    @Slot(str, result=bool)
    def canFavorite(self, track_key: str) -> bool:
        try:
            return TrackRef.parse(track_key).is_persistent
        except (TypeError, ValueError):
            return False

    @Slot(str, result=bool)
    def toggleFavorite(self, track_key: str) -> bool:
        try:
            track_ref = TrackRef.parse(track_key)
        except (TypeError, ValueError):
            self.actionFailed.emit(track_key, "歌曲身份无效，无法更改收藏。")
            return False
        if not track_ref.is_persistent:
            self.actionFailed.emit(
                track_ref.canonical_key,
                "临时歌曲只属于当前会话，不能加入长期收藏。",
            )
            return False

        before = self._status.isFavorite(track_ref.canonical_key)
        try:
            changed = self._service.toggleFavorite(track_ref.canonical_key)
        except Exception:
            self._logger.exception(
                "Unexpected favorite action failure for track=%r",
                track_ref.canonical_key,
            )
            changed = False
        if not changed:
            self.actionFailed.emit(
                track_ref.canonical_key,
                "收藏状态保存失败，已保留原状态。",
            )
            return False

        after = self._status.isFavorite(track_ref.canonical_key)
        if after == before:
            # The service signal normally synchronizes the cache synchronously.
            # A refresh is a safe fallback and never invents optimistic state.
            self._status.refresh()
            after = self._status.isFavorite(track_ref.canonical_key)
        message = "已添加到收藏。" if after else "已取消收藏。"
        self.actionCompleted.emit(track_ref.canonical_key, after, message)
        return True
