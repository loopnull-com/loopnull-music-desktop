from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Property, Signal, Slot

from native.domain.media_identity import TrackRef
from native.repositories.user_state import UserStateRepository


class FavoriteStatusAdapter(QObject):
    """Read-only, cached favorite lookup for visible QML delegates."""

    revisionChanged = Signal()
    loadingChanged = Signal()
    errorChanged = Signal()
    errorMessageChanged = Signal()

    def __init__(
        self,
        repository: UserStateRepository,
        *,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._repository = repository
        self._logger = logger or logging.getLogger(__name__)
        self._keys: set[str] = set()
        self._revision = 0
        self._loading = False
        self._error = False
        self._error_message = ""

    def get_revision(self) -> int:
        return self._revision

    revision = Property(int, get_revision, notify=revisionChanged, final=True)

    def get_loading(self) -> bool:
        return self._loading

    loading = Property(bool, get_loading, notify=loadingChanged, final=True)

    def get_error(self) -> bool:
        return self._error

    error = Property(bool, get_error, notify=errorChanged, final=True)

    def get_error_message(self) -> str:
        return self._error_message

    errorMessage = Property(
        str,
        get_error_message,
        notify=errorMessageChanged,
        final=True,
    )

    @Slot(str, result=bool)
    def isFavorite(self, track_key: str) -> bool:
        try:
            track_ref = TrackRef.parse(track_key)
        except (TypeError, ValueError):
            return False
        if not track_ref.is_persistent:
            return False
        return track_ref.canonical_key in self._keys

    @Slot(result=bool)
    def refresh(self) -> bool:
        if self._loading:
            return False
        self._set_loading(True)
        try:
            if not self._repository.initialized:
                self._repository.initialize()
            total = self._repository.count_favorites()
            records = []
            offset = 0
            while offset < total:
                page = self._repository.list_favorites(offset, min(200, total - offset))
                if not page:
                    raise RuntimeError("favorite paging ended before its total")
                records.extend(page)
                offset += len(page)
            keys = {record.track_ref.canonical_key for record in records}
        except Exception as exc:
            self._logger.exception("Could not refresh favorite status", exc_info=exc)
            self._set_error(True, "收藏状态暂时无法读取。")
            return False
        finally:
            self._set_loading(False)
        changed = keys != self._keys
        self._keys = keys
        self._set_error(False, "")
        if changed:
            self._revision += 1
            self.revisionChanged.emit()
        return True

    @Slot(str, bool)
    def synchronizeFavoriteChange(self, track_key: str, is_favorite: bool) -> None:
        try:
            track_ref = TrackRef.parse(track_key)
        except (TypeError, ValueError):
            self.refresh()
            return
        key = track_ref.canonical_key
        before = key in self._keys
        if is_favorite:
            self._keys.add(key)
        else:
            self._keys.discard(key)
        if before != is_favorite:
            self._revision += 1
            self.revisionChanged.emit()

    def _set_loading(self, value: bool) -> None:
        if value == self._loading:
            return
        self._loading = value
        self.loadingChanged.emit()

    def _set_error(self, value: bool, message: str) -> None:
        old_error = self._error
        old_message = self._error_message
        self._error = value
        self._error_message = message
        if old_error != value:
            self.errorChanged.emit()
        if old_message != message:
            self.errorMessageChanged.emit()
