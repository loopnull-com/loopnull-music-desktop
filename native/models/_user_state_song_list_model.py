from __future__ import annotations

import logging
from enum import Enum

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    Property,
    Signal,
    Slot,
)

from native.core.errors import UserStateError
from native.domain.media_identity import TrackRef
from native.domain.unified_library import DEFAULT_UNIFIED_LIBRARY_PAGE_SIZE
from native.repositories.user_state import UserStateRepository
from native.services.unified_library import UnifiedLibraryService


class UserStateSongListErrorCode(str, Enum):
    NO_ERROR = "no_error"
    INVALID_REQUEST = "invalid_request"
    DATABASE_ERROR = "database_error"
    UNKNOWN_ERROR = "unknown_error"


class UserStateSongListModelBase(QAbstractListModel):
    """Shared paging mechanics for read-only durable state snapshots."""

    countChanged = Signal()
    loadedCountChanged = Signal()
    totalCountChanged = Signal()
    hasMoreChanged = Signal()
    loadingChanged = Signal()
    emptyChanged = Signal()
    hasErrorChanged = Signal()
    errorCodeChanged = Signal()
    errorMessageChanged = Signal()

    def __init__(
        self,
        repository: UserStateRepository,
        unified_library: UnifiedLibraryService,
        *,
        page_size: int = DEFAULT_UNIFIED_LIBRARY_PAGE_SIZE,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(repository, UserStateRepository):
            raise TypeError("repository must be UserStateRepository")
        if not isinstance(unified_library, UnifiedLibraryService):
            raise TypeError("unified_library must be UnifiedLibraryService")
        if type(page_size) is not int or page_size <= 0:
            raise ValueError("page_size must be a positive integer")
        super().__init__(parent)
        self._repository = repository
        self._unified_library = unified_library
        self._page_size = page_size
        self._logger = logger or logging.getLogger(__name__)
        self._items: list[object] = []
        self._total_count = 0
        self._loading = False
        self._pagination_valid = True
        self._error_code = UserStateSongListErrorCode.NO_ERROR
        self._error_message = ""

    @property
    def repository(self) -> UserStateRepository:
        return self._repository

    @property
    def unified_library(self) -> UnifiedLibraryService:
        return self._unified_library

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def get_count(self) -> int:
        return len(self._items)

    count = Property(int, get_count, notify=countChanged, final=True)
    loadedCount = Property(
        int,
        get_count,
        notify=loadedCountChanged,
        final=True,
    )

    def get_total_count(self) -> int:
        return self._total_count

    totalCount = Property(
        int,
        get_total_count,
        notify=totalCountChanged,
        final=True,
    )

    def get_has_more(self) -> bool:
        return self._pagination_valid and len(self._items) < self._total_count

    hasMore = Property(bool, get_has_more, notify=hasMoreChanged, final=True)

    def get_loading(self) -> bool:
        return self._loading

    loading = Property(bool, get_loading, notify=loadingChanged, final=True)

    def get_empty(self) -> bool:
        return self._total_count == 0

    empty = Property(bool, get_empty, notify=emptyChanged, final=True)

    def get_has_error(self) -> bool:
        return self._error_code is not UserStateSongListErrorCode.NO_ERROR

    hasError = Property(bool, get_has_error, notify=hasErrorChanged, final=True)
    error = Property(bool, get_has_error, notify=hasErrorChanged, final=True)

    def get_error_code(self) -> str:
        return self._error_code.value

    errorCode = Property(
        str,
        get_error_code,
        notify=errorCodeChanged,
        final=True,
    )

    def get_error_message(self) -> str:
        return self._error_message

    errorMessage = Property(
        str,
        get_error_message,
        notify=errorMessageChanged,
        final=True,
    )

    def get_page_size(self) -> int:
        return self._page_size

    pageSize = Property(int, get_page_size, constant=True, final=True)

    def canFetchMore(self, parent: QModelIndex = QModelIndex()) -> bool:
        return not parent.isValid() and not self._loading and self.get_has_more()

    def fetchMore(self, parent: QModelIndex = QModelIndex()) -> None:
        if not parent.isValid():
            self.loadMore()

    @Slot(result=bool)
    def refresh(self) -> bool:
        if self._loading:
            return False
        self._set_loading(True)
        old_state = self._observable_state()
        try:
            self._ensure_repository_ready()
            items, total = self._first_page()
            self._replace_items(items, total)
            self._pagination_valid = True
            self._clear_error()
            self._emit_observable_changes(old_state)
            return True
        except Exception as exc:
            self._record_failure(exc, operation="refresh")
            self._pagination_valid = False
            self._emit_observable_changes(old_state)
            return False
        finally:
            self._set_loading(False)

    @Slot(result=bool)
    def loadMore(self) -> bool:
        if self._loading or not self.get_has_more():
            return False
        self._set_loading(True)
        old_state = self._observable_state()
        try:
            self._ensure_repository_ready()
            offset = len(self._items)
            total = self._count_records()
            records = self._list_records(offset, self._page_size)
            latest_total = self._count_records()
            existing = {self._item_track_ref(item) for item in self._items}
            page_refs = [self._record_track_ref(record) for record in records]
            if (
                total != self._total_count
                or latest_total != total
                or len(page_refs) != len(set(page_refs))
                or bool(existing.intersection(page_refs))
            ):
                items, total = self._first_page()
                self._replace_items(items, total)
            elif records:
                self._append_items(
                    [self._snapshot(record) for record in records],
                    latest_total,
                )
            self._clear_error()
            self._emit_observable_changes(old_state)
            return bool(records)
        except Exception as exc:
            self._record_failure(exc, operation="load more")
            return False
        finally:
            self._set_loading(False)

    def _first_page(self) -> tuple[list[object], int]:
        total = self._count_records()
        records = self._list_records(0, self._page_size)
        latest_total = self._count_records()
        if latest_total != total:
            total = latest_total
            records = self._list_records(0, self._page_size)
        refs = [self._record_track_ref(record) for record in records]
        if len(refs) != len(set(refs)):
            raise ValueError("state paging returned duplicate TrackRef values")
        if len(records) > total:
            raise ValueError("state paging exceeded the reported total")
        return [self._snapshot(record) for record in records], total

    def _snapshot(self, record: object) -> object:
        track_ref = self._record_track_ref(record)
        try:
            song = self._unified_library.resolve(track_ref)
        except Exception:
            self._logger.warning(
                "Could not resolve durable state TrackRef=%r",
                track_ref.canonical_key,
                exc_info=True,
            )
            song = None
        return self._build_snapshot(record, song)

    def _replace_items(self, items: list[object], total_count: int) -> None:
        self.beginResetModel()
        self._items = items
        self._total_count = max(total_count, len(items))
        self.endResetModel()

    def _append_items(self, items: list[object], total_count: int) -> None:
        first = len(self._items)
        last = first + len(items) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._items.extend(items)
        self._total_count = max(total_count, len(self._items))
        self.endInsertRows()

    def _ensure_repository_ready(self) -> None:
        if not self._repository.initialized:
            self._repository.initialize()

    def _set_loading(self, value: bool) -> None:
        if value == self._loading:
            return
        self._loading = value
        self.loadingChanged.emit()

    def _clear_error(self) -> None:
        self._set_error(UserStateSongListErrorCode.NO_ERROR, "")

    def _record_failure(self, error: Exception, *, operation: str) -> None:
        if isinstance(error, (TypeError, ValueError)):
            code = UserStateSongListErrorCode.INVALID_REQUEST
        elif isinstance(error, UserStateError):
            code = UserStateSongListErrorCode.DATABASE_ERROR
        else:
            code = UserStateSongListErrorCode.UNKNOWN_ERROR
        self._logger.exception(
            "%s could not %s",
            type(self).__name__,
            operation,
            exc_info=error,
        )
        self._set_error(code, "The user-state song list could not be read.")

    def _set_error(
        self,
        code: UserStateSongListErrorCode,
        message: str,
    ) -> None:
        old_has_error = self.get_has_error()
        old_code = self._error_code
        old_message = self._error_message
        self._error_code = code
        self._error_message = message
        if old_has_error != self.get_has_error():
            self.hasErrorChanged.emit()
        if old_code is not code:
            self.errorCodeChanged.emit()
        if old_message != message:
            self.errorMessageChanged.emit()

    def _observable_state(self) -> tuple[int, int, bool, bool]:
        return (
            len(self._items),
            self._total_count,
            self.get_has_more(),
            self.get_empty(),
        )

    def _emit_observable_changes(
        self,
        old_state: tuple[int, int, bool, bool],
    ) -> None:
        new_state = self._observable_state()
        if old_state[0] != new_state[0]:
            self.countChanged.emit()
            self.loadedCountChanged.emit()
        for old, new, signal in zip(
            old_state[1:],
            new_state[1:],
            (
                self.totalCountChanged,
                self.hasMoreChanged,
                self.emptyChanged,
            ),
            strict=True,
        ):
            if old != new:
                signal.emit()

    def _count_records(self) -> int:
        raise NotImplementedError

    def _list_records(self, offset: int, limit: int) -> list[object]:
        raise NotImplementedError

    def _record_track_ref(self, record: object) -> TrackRef:
        raise NotImplementedError

    def _item_track_ref(self, item: object) -> TrackRef:
        raise NotImplementedError

    def _build_snapshot(self, record: object, song: object | None) -> object:
        raise NotImplementedError
