from __future__ import annotations

import logging
from enum import Enum, IntEnum
from typing import Final

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    Property,
    QUrl,
    Qt,
    Signal,
    Slot,
)

from native.domain.media_identity import MediaSource, TrackRef
from native.domain.unified_library import (
    DEFAULT_UNIFIED_LIBRARY_PAGE_SIZE,
    UnifiedLibraryError,
    UnifiedLibraryErrorCode,
    UnifiedLibraryQuery,
    UnifiedLibraryResult,
    UnifiedLibrarySort,
    UnifiedSong,
)
from native.services.temporary_song_session import TemporarySongSessionChange
from native.services.unified_library import UnifiedLibraryService


class UnifiedSongRole(IntEnum):
    TRACK_KEY = int(Qt.ItemDataRole.UserRole) + 1
    SOURCE = TRACK_KEY + 1
    LOCAL_ID = SOURCE + 1
    TITLE = LOCAL_ID + 1
    ARTIST = TITLE + 1
    ALBUM = ARTIST + 1
    DURATION = ALBUM + 1
    AVAILABLE = DURATION + 1
    AUDIO_MISSING = AVAILABLE + 1
    ARTWORK_URL = AUDIO_MISSING + 1
    ARTWORK_MISSING = ARTWORK_URL + 1
    MEDIA_NAME = ARTWORK_MISSING + 1
    PERSISTENT = MEDIA_NAME + 1
    SESSION_SCOPED = PERSISTENT + 1
    STORAGE_MODE = SESSION_SCOPED + 1


_ROLE_NAMES: Final = {
    UnifiedSongRole.TRACK_KEY: b"trackKey",
    UnifiedSongRole.SOURCE: b"source",
    UnifiedSongRole.LOCAL_ID: b"localId",
    UnifiedSongRole.TITLE: b"title",
    UnifiedSongRole.ARTIST: b"artist",
    UnifiedSongRole.ALBUM: b"album",
    UnifiedSongRole.DURATION: b"duration",
    UnifiedSongRole.AVAILABLE: b"available",
    UnifiedSongRole.AUDIO_MISSING: b"audioMissing",
    UnifiedSongRole.ARTWORK_URL: b"artworkUrl",
    UnifiedSongRole.ARTWORK_MISSING: b"artworkMissing",
    UnifiedSongRole.MEDIA_NAME: b"mediaName",
    UnifiedSongRole.PERSISTENT: b"persistent",
    UnifiedSongRole.SESSION_SCOPED: b"sessionScoped",
    UnifiedSongRole.STORAGE_MODE: b"storageMode",
}
_DATA_CHANGED_ROLES: Final = [int(role) for role in UnifiedSongRole]


class UnifiedAvailabilityFilter(str, Enum):
    ALL = "all"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class UnifiedSongListModel(QAbstractListModel):
    """Paged QML view over one immutable cross-source query."""

    countChanged = Signal()
    totalCountChanged = Signal()
    hasMoreChanged = Signal()
    loadingChanged = Signal()
    emptyChanged = Signal()
    hasErrorChanged = Signal()
    errorCodeChanged = Signal()
    errorMessageChanged = Signal()
    searchTextChanged = Signal()
    sortOrderChanged = Signal()
    userEnabledChanged = Signal()
    temporaryEnabledChanged = Signal()
    availabilityFilterChanged = Signal()

    def __init__(
        self,
        service: UnifiedLibraryService,
        *,
        page_size: int = DEFAULT_UNIFIED_LIBRARY_PAGE_SIZE,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(service, UnifiedLibraryService):
            raise TypeError("service must be UnifiedLibraryService")
        if type(page_size) is not int:
            raise TypeError("page_size must be an integer and not bool")
        if page_size <= 0:
            raise ValueError("page_size must be a positive integer")
        super().__init__(parent)
        self._service = service
        self._page_size = page_size
        self._logger = logger or logging.getLogger(__name__)
        self._items: list[UnifiedSong] = []
        self._rows_by_track_ref: dict[TrackRef, int] = {}
        self._total_count = 0
        self._loading = False
        self._error_code = UnifiedLibraryErrorCode.NO_ERROR
        self._error_message = ""
        self._search_text = ""
        self._sort_order = UnifiedLibrarySort.TITLE_ASC
        self._user_enabled = True
        self._temporary_enabled = True
        self._availability_filter = UnifiedAvailabilityFilter.ALL
        self._query_generation = 0
        self._pagination_valid = True

    @property
    def service(self) -> UnifiedLibraryService:
        return self._service

    @property
    def query(self) -> UnifiedLibraryQuery:
        return self._query_for(offset=0)

    @property
    def query_generation(self) -> int:
        return self._query_generation

    def roleNames(self) -> dict[int, bytes]:
        return {int(role): name for role, name in _ROLE_NAMES.items()}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(
        self,
        index: QModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> object:
        if (
            not index.isValid()
            or index.column() != 0
            or index.row() < 0
            or index.row() >= len(self._items)
        ):
            return None
        try:
            song_role = UnifiedSongRole(role)
        except (TypeError, ValueError):
            return None

        item = self._items[index.row()]
        if song_role is UnifiedSongRole.TRACK_KEY:
            return item.track_ref.canonical_key
        if song_role is UnifiedSongRole.SOURCE:
            return item.track_ref.source.value
        if song_role is UnifiedSongRole.LOCAL_ID:
            return item.track_ref.local_id
        if song_role is UnifiedSongRole.TITLE:
            return item.title
        if song_role is UnifiedSongRole.ARTIST:
            return item.artist
        if song_role is UnifiedSongRole.ALBUM:
            return item.album
        if song_role is UnifiedSongRole.DURATION:
            return item.duration
        if song_role is UnifiedSongRole.AVAILABLE:
            return item.available
        if song_role is UnifiedSongRole.AUDIO_MISSING:
            return item.audio_missing
        if song_role is UnifiedSongRole.ARTWORK_URL:
            return (
                QUrl()
                if item.resolved_artwork_path is None
                else QUrl.fromLocalFile(str(item.resolved_artwork_path))
            )
        if song_role is UnifiedSongRole.ARTWORK_MISSING:
            return item.artwork_missing
        if song_role is UnifiedSongRole.MEDIA_NAME:
            return item.media_name
        if song_role is UnifiedSongRole.PERSISTENT:
            return item.persistent
        if song_role is UnifiedSongRole.SESSION_SCOPED:
            return item.session_scoped
        if song_role is UnifiedSongRole.STORAGE_MODE:
            return (
                "" if item.storage_mode is None else item.storage_mode.value
            )
        return None

    def get_count(self) -> int:
        return len(self._items)

    count = Property(int, get_count, notify=countChanged, final=True)

    def get_total_count(self) -> int:
        return self._total_count

    totalCount = Property(
        int,
        get_total_count,
        notify=totalCountChanged,
        final=True,
    )

    def get_has_more(self) -> bool:
        return (
            self._pagination_valid
            and len(self._items) < self._total_count
        )

    hasMore = Property(bool, get_has_more, notify=hasMoreChanged, final=True)

    def get_loading(self) -> bool:
        return self._loading

    loading = Property(bool, get_loading, notify=loadingChanged, final=True)

    def get_empty(self) -> bool:
        return self._total_count == 0

    empty = Property(bool, get_empty, notify=emptyChanged, final=True)

    def get_has_error(self) -> bool:
        return self._error_code is not UnifiedLibraryErrorCode.NO_ERROR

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

    def get_search_text(self) -> str:
        return self._search_text

    searchText = Property(
        str,
        get_search_text,
        notify=searchTextChanged,
        final=True,
    )

    def get_sort_order(self) -> str:
        return self._sort_order.value

    sortOrder = Property(
        str,
        get_sort_order,
        notify=sortOrderChanged,
        final=True,
    )

    def get_user_enabled(self) -> bool:
        return self._user_enabled

    userEnabled = Property(
        bool,
        get_user_enabled,
        notify=userEnabledChanged,
        final=True,
    )

    def get_temporary_enabled(self) -> bool:
        return self._temporary_enabled

    temporaryEnabled = Property(
        bool,
        get_temporary_enabled,
        notify=temporaryEnabledChanged,
        final=True,
    )

    def get_availability_filter(self) -> str:
        return self._availability_filter.value

    availabilityFilter = Property(
        str,
        get_availability_filter,
        notify=availabilityFilterChanged,
        final=True,
    )

    def canFetchMore(self, parent: QModelIndex = QModelIndex()) -> bool:
        return (
            not parent.isValid()
            and not self._loading
            and self.get_has_more()
        )

    def fetchMore(self, parent: QModelIndex = QModelIndex()) -> None:
        if not parent.isValid():
            self.loadMore()

    @Slot(result=bool)
    def refresh(self) -> bool:
        if self._loading:
            return False
        self._set_loading(True)
        old_state = self._observable_state()
        generation = self._query_generation
        try:
            result = self._execute_query(self._query_for(offset=0))
            if generation != self._query_generation:
                return False
            self._replace_items(list(result.items), result.total_count)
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
        generation = self._query_generation
        try:
            result = self._execute_query(
                self._query_for(offset=len(self._items))
            )
            if generation != self._query_generation:
                return False
            existing = set(self._rows_by_track_ref)
            page_refs = [item.track_ref for item in result.items]
            if (
                result.total_count != self._total_count
                or len(page_refs) != len(set(page_refs))
                or bool(existing.intersection(page_refs))
            ):
                first = self._execute_query(self._query_for(offset=0))
                self._replace_items(list(first.items), first.total_count)
            elif result.items:
                self._append_items(list(result.items), result.total_count)
            self._clear_error()
            self._emit_observable_changes(old_state)
            return bool(result.items)
        except Exception as exc:
            self._record_failure(exc, operation="load more")
            return False
        finally:
            self._set_loading(False)

    @Slot(str, result=bool)
    def setSearchText(self, search_text: str) -> bool:
        return self.applyQuery(
            search_text,
            self._sort_order.value,
            self._user_enabled,
            self._temporary_enabled,
        )

    @Slot(str, result=bool)
    def setSortOrder(self, sort_order: str) -> bool:
        return self.applyQuery(
            self._search_text,
            sort_order,
            self._user_enabled,
            self._temporary_enabled,
        )

    @Slot(str, bool, result=bool)
    def setSourceEnabled(self, source: str, enabled: bool) -> bool:
        try:
            parsed = MediaSource(source)
        except (TypeError, ValueError) as exc:
            self._record_failure(exc, operation="set source")
            return False
        if type(enabled) is not bool:
            self._record_failure(
                TypeError("enabled must be bool"),
                operation="set source",
            )
            return False
        values = {
            MediaSource.USER: self._user_enabled,
            MediaSource.TEMPORARY: self._temporary_enabled,
        }
        if parsed not in values:
            self._record_failure(
                ValueError("unsupported media source"),
                operation="set source",
            )
            return False
        values[parsed] = enabled
        return self.applyQuery(
            self._search_text,
            self._sort_order.value,
            values[MediaSource.USER],
            values[MediaSource.TEMPORARY],
        )

    @Slot(bool, result=bool)
    def setUserEnabled(self, enabled: bool) -> bool:
        return self.setSourceEnabled(MediaSource.USER.value, enabled)

    @Slot(bool, result=bool)
    def setTemporaryEnabled(self, enabled: bool) -> bool:
        return self.setSourceEnabled(MediaSource.TEMPORARY.value, enabled)

    @Slot(str, result=bool)
    def setAvailabilityFilter(self, availability_filter: str) -> bool:
        try:
            parsed = UnifiedAvailabilityFilter(availability_filter)
        except (TypeError, ValueError) as exc:
            self._record_failure(exc, operation="set availability filter")
            return False
        if parsed is self._availability_filter:
            return False
        old_has_more = self.get_has_more()
        self._availability_filter = parsed
        self._query_generation += 1
        self._pagination_valid = False
        if old_has_more != self.get_has_more():
            self.hasMoreChanged.emit()
        self.availabilityFilterChanged.emit()
        return self.refresh()

    @Slot(result=bool)
    def clearQuery(self) -> bool:
        return self.applyDisplayQuery(
            "",
            UnifiedLibrarySort.TITLE_ASC.value,
            True,
            True,
            UnifiedAvailabilityFilter.ALL.value,
        )

    @Slot(str, str, bool, bool, str, result=bool)
    def applyDisplayQuery(
        self,
        search_text: str,
        sort_order: str,
        user_enabled: bool,
        temporary_enabled: bool,
        availability_filter: str,
    ) -> bool:
        try:
            parsed = UnifiedAvailabilityFilter(availability_filter)
        except (TypeError, ValueError) as exc:
            self._record_failure(exc, operation="apply display query")
            return False
        availability_changed = parsed is not self._availability_filter
        if availability_changed:
            self._availability_filter = parsed
            self.availabilityFilterChanged.emit()
        changed = self.applyQuery(
            search_text,
            sort_order,
            user_enabled,
            temporary_enabled,
        )
        if changed:
            return True
        if availability_changed:
            self._query_generation += 1
            self._pagination_valid = False
            return self.refresh()
        return False

    @Slot(str, str, bool, bool, result=bool)
    def applyQuery(
        self,
        search_text: str,
        sort_order: str,
        user_enabled: bool,
        temporary_enabled: bool,
    ) -> bool:
        try:
            parsed_sort = UnifiedLibrarySort(sort_order)
            for value in (
                user_enabled,
                temporary_enabled,
            ):
                if type(value) is not bool:
                    raise TypeError("source enabled values must be bool")
            sources = frozenset(
                source
                for source, enabled in (
                    (MediaSource.USER, user_enabled),
                    (MediaSource.TEMPORARY, temporary_enabled),
                )
                if enabled
            )
            validated = UnifiedLibraryQuery(
                search_text=search_text,
                sources=sources,
                sort_order=parsed_sort,
                offset=0,
                limit=self._page_size,
            )
        except (TypeError, ValueError) as exc:
            self._record_failure(exc, operation="apply query")
            return False

        old_values = (
            self._search_text,
            self._sort_order,
            self._user_enabled,
            self._temporary_enabled,
        )
        new_values = (
            validated.search_text,
            validated.sort_order,
            user_enabled,
            temporary_enabled,
        )
        if new_values == old_values:
            return False

        old_has_more = self.get_has_more()
        self._search_text = validated.search_text
        self._sort_order = validated.sort_order
        self._user_enabled = user_enabled
        self._temporary_enabled = temporary_enabled
        self._query_generation += 1
        self._pagination_valid = False
        if old_has_more != self.get_has_more():
            self.hasMoreChanged.emit()
        signals = (
            self.searchTextChanged,
            self.sortOrderChanged,
            self.userEnabledChanged,
            self.temporaryEnabledChanged,
        )
        for old, new, signal in zip(
            old_values,
            new_values,
            signals,
            strict=True,
        ):
            if old != new:
                signal.emit()
        return self.refresh()

    @Slot(str, result=int)
    def indexOfTrackKey(self, track_key: str) -> int:
        try:
            track_ref = TrackRef.parse(track_key)
        except (TypeError, ValueError):
            return -1
        return self._rows_by_track_ref.get(track_ref, -1)

    @Slot(int, result=str)
    def getTrackKey(self, row: int) -> str:
        if type(row) is not int or row < 0 or row >= len(self._items):
            return ""
        return self._items[row].track_ref.canonical_key

    @Slot(str, result=bool)
    def reloadTrack(self, track_key: str) -> bool:
        if self._loading:
            return False
        try:
            track_ref = TrackRef.parse(track_key)
        except (TypeError, ValueError) as exc:
            self._record_failure(exc, operation="reload a track")
            return False

        row = self._rows_by_track_ref.get(track_ref)
        try:
            item = self._service.resolve(track_ref)
        except Exception as exc:
            self._record_failure(exc, operation="reload a track")
            return False

        if item is None:
            if row is None:
                return self.refresh()
            old_state = self._observable_state()
            self._remove_row(row)
            self._total_count = max(
                len(self._items),
                self._total_count - 1,
            )
            self._clear_error()
            self._emit_observable_changes(old_state)
            return True

        if row is None:
            return self.refresh()
        self._items[row] = item
        model_index = self.index(row, 0)
        self.dataChanged.emit(
            model_index,
            model_index,
            _DATA_CHANGED_ROLES,
        )
        self._clear_error()
        return True

    def synchronizeTemporaryChange(
        self,
        change: TemporarySongSessionChange,
    ) -> bool:
        if not isinstance(change, TemporarySongSessionChange):
            raise TypeError("change must be TemporarySongSessionChange")
        return self.refresh()

    def _query_for(self, *, offset: int) -> UnifiedLibraryQuery:
        sources = frozenset(
            source
            for source, enabled in (
                (MediaSource.USER, self._user_enabled),
                (MediaSource.TEMPORARY, self._temporary_enabled),
            )
            if enabled
        )
        return UnifiedLibraryQuery(
            search_text=self._search_text,
            sources=sources,
            sort_order=self._sort_order,
            offset=offset,
            limit=self._page_size,
        )

    def _execute_query(
        self,
        query: UnifiedLibraryQuery,
    ) -> UnifiedLibraryResult:
        if self._availability_filter is UnifiedAvailabilityFilter.ALL:
            return self._service.query(query)
        return self._service.query_by_availability(
            query,
            available=(
                self._availability_filter
                is UnifiedAvailabilityFilter.AVAILABLE
            ),
        )

    def _replace_items(
        self,
        items: list[UnifiedSong],
        total_count: int,
    ) -> None:
        self._validate_items(items)
        self.beginResetModel()
        self._items = items
        self._total_count = max(total_count, len(items))
        self._rebuild_row_index()
        self.endResetModel()

    def _append_items(
        self,
        items: list[UnifiedSong],
        total_count: int,
    ) -> None:
        self._validate_items(items)
        first = len(self._items)
        last = first + len(items) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._items.extend(items)
        for row, item in enumerate(items, start=first):
            self._rows_by_track_ref[item.track_ref] = row
        self._total_count = max(total_count, len(self._items))
        self.endInsertRows()

    @staticmethod
    def _validate_items(items: list[UnifiedSong]) -> None:
        if any(not isinstance(item, UnifiedSong) for item in items):
            raise TypeError("items must contain only UnifiedSong")
        refs = [item.track_ref for item in items]
        if len(refs) != len(set(refs)):
            raise ValueError("items must not contain duplicate TrackRef values")

    def _remove_row(self, row: int) -> None:
        self.beginRemoveRows(QModelIndex(), row, row)
        self._items.pop(row)
        self._rebuild_row_index()
        self.endRemoveRows()

    def _rebuild_row_index(self) -> None:
        self._rows_by_track_ref = {
            item.track_ref: row for row, item in enumerate(self._items)
        }

    def _record_failure(self, error: Exception, *, operation: str) -> None:
        if isinstance(error, UnifiedLibraryError):
            code = error.code
            message = str(error)
        elif isinstance(error, (TypeError, ValueError)):
            code = UnifiedLibraryErrorCode.INVALID_QUERY
            message = "The unified-library request is invalid."
        else:
            code = UnifiedLibraryErrorCode.UNKNOWN_ERROR
            message = "The unified library is temporarily unavailable."
        self._logger.exception(
            "UnifiedSongListModel could not %s",
            operation,
            exc_info=error,
        )
        self._set_error(code, message)

    def _set_loading(self, value: bool) -> None:
        if value == self._loading:
            return
        self._loading = value
        self.loadingChanged.emit()

    def _clear_error(self) -> None:
        self._set_error(UnifiedLibraryErrorCode.NO_ERROR, "")

    def _set_error(
        self,
        code: UnifiedLibraryErrorCode,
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
        signals = (
            self.countChanged,
            self.totalCountChanged,
            self.hasMoreChanged,
            self.emptyChanged,
        )
        for old, new, signal in zip(
            old_state,
            new_state,
            signals,
            strict=True,
        ):
            if old != new:
                signal.emit()
