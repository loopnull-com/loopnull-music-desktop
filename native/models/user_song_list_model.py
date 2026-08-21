from __future__ import annotations

import logging
from enum import Enum, IntEnum
from pathlib import Path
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

from native.core.errors import (
    UserLibraryDatabaseCorruptError,
    UserLibraryDatabaseError,
    UserLibraryError,
    UserLibrarySchemaError,
    UserSongPathError,
)
from native.domain.media_identity import TrackRef
from native.domain.user_library import (
    UserSong,
    UserSongListItem,
    normalize_public_id,
)
from native.repositories.user_library import UserLibraryRepository

DEFAULT_USER_SONG_PAGE_SIZE: Final = 50


class UserSongListErrorCode(str, Enum):
    NO_ERROR = "no_error"
    DATABASE_ERROR = "database_error"
    DATABASE_CORRUPT = "database_corrupt"
    INVALID_QUERY = "invalid_query"
    PATH_RESOLUTION_ERROR = "path_resolution_error"
    UNKNOWN_ERROR = "unknown_error"


class UserSongRole(IntEnum):
    PUBLIC_ID = int(Qt.ItemDataRole.UserRole) + 1
    TRACK_KEY = PUBLIC_ID + 1
    SOURCE = TRACK_KEY + 1
    TITLE = SOURCE + 1
    ARTIST = TITLE + 1
    ALBUM = ARTIST + 1
    DURATION = ALBUM + 1
    STORAGE_MODE = DURATION + 1
    AVAILABLE = STORAGE_MODE + 1
    AUDIO_MISSING = AVAILABLE + 1
    ARTWORK_URL = AUDIO_MISSING + 1
    ARTWORK_MISSING = ARTWORK_URL + 1
    MEDIA_NAME = ARTWORK_MISSING + 1
    IMPORTED_AT_UTC = MEDIA_NAME + 1


_ROLE_NAMES: Final = {
    UserSongRole.PUBLIC_ID: b"publicId",
    UserSongRole.TRACK_KEY: b"trackKey",
    UserSongRole.SOURCE: b"source",
    UserSongRole.TITLE: b"title",
    UserSongRole.ARTIST: b"artist",
    UserSongRole.ALBUM: b"album",
    UserSongRole.DURATION: b"duration",
    UserSongRole.STORAGE_MODE: b"storageMode",
    UserSongRole.AVAILABLE: b"available",
    UserSongRole.AUDIO_MISSING: b"audioMissing",
    UserSongRole.ARTWORK_URL: b"artworkUrl",
    UserSongRole.ARTWORK_MISSING: b"artworkMissing",
    UserSongRole.MEDIA_NAME: b"mediaName",
    UserSongRole.IMPORTED_AT_UTC: b"importedAtUtc",
}
_DATA_CHANGED_ROLES: Final = [int(role) for role in UserSongRole]


class UserSongListModel(QAbstractListModel):
    """Paged Qt view over permanent REFERENCE and MANAGED user songs."""

    countChanged = Signal()
    totalCountChanged = Signal()
    hasMoreChanged = Signal()
    loadingChanged = Signal()
    emptyChanged = Signal()
    hasErrorChanged = Signal()
    errorCodeChanged = Signal()
    errorMessageChanged = Signal()
    searchTextChanged = Signal()

    songRemoved = Signal(str)
    songReloaded = Signal(str)
    songAvailabilityChanged = Signal(str, bool)

    def __init__(
        self,
        repository: UserLibraryRepository,
        *,
        page_size: int = DEFAULT_USER_SONG_PAGE_SIZE,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(repository, UserLibraryRepository):
            raise TypeError("repository must be a UserLibraryRepository")
        if type(page_size) is not int:
            raise TypeError("page_size must be an integer and not bool")
        if page_size <= 0:
            raise ValueError("page_size must be a positive integer")

        super().__init__(parent)
        self._repository = repository
        self._page_size = page_size
        self._logger = logger or logging.getLogger(__name__)
        self._items: list[UserSongListItem] = []
        self._rows_by_public_id: dict[str, int] = {}
        self._total_count = 0
        self._loading = False
        self._repository_ready = False
        self._error_code = UserSongListErrorCode.NO_ERROR
        self._error_message = ""
        self._search_text = ""

    @property
    def repository(self) -> UserLibraryRepository:
        """Injected Repository, exposed only to Python composition/tests."""

        return self._repository

    @property
    def page_size(self) -> int:
        return self._page_size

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
            song_role = UserSongRole(role)
        except (TypeError, ValueError):
            return None

        item = self._items[index.row()]
        song = item.song
        metadata = song.metadata
        if song_role is UserSongRole.PUBLIC_ID:
            return song.public_id
        if song_role is UserSongRole.TRACK_KEY:
            return item.track_ref.canonical_key
        if song_role is UserSongRole.SOURCE:
            return item.track_ref.source.value
        if song_role is UserSongRole.TITLE:
            return metadata.title
        if song_role is UserSongRole.ARTIST:
            return metadata.display_artist
        if song_role is UserSongRole.ALBUM:
            return metadata.album or ""
        if song_role is UserSongRole.DURATION:
            return metadata.duration_ms
        if song_role is UserSongRole.STORAGE_MODE:
            return song.storage_mode.value
        if song_role is UserSongRole.AVAILABLE:
            return not item.audio_missing
        if song_role is UserSongRole.AUDIO_MISSING:
            return item.audio_missing
        if song_role is UserSongRole.ARTWORK_URL:
            return (
                QUrl()
                if item.artwork_missing
                or item.resolved_artwork_path is None
                else QUrl.fromLocalFile(str(item.resolved_artwork_path))
            )
        if song_role is UserSongRole.ARTWORK_MISSING:
            return item.artwork_missing
        if song_role is UserSongRole.MEDIA_NAME:
            return self._media_name(item)
        if song_role is UserSongRole.IMPORTED_AT_UTC:
            return song.imported_at.isoformat()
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
        return len(self._items) < self._total_count

    hasMore = Property(bool, get_has_more, notify=hasMoreChanged, final=True)

    def get_loading(self) -> bool:
        return self._loading

    loading = Property(bool, get_loading, notify=loadingChanged, final=True)

    def get_empty(self) -> bool:
        return self._total_count == 0

    empty = Property(bool, get_empty, notify=emptyChanged, final=True)

    def get_has_error(self) -> bool:
        return self._error_code is not UserSongListErrorCode.NO_ERROR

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
        try:
            self._ensure_repository_ready()
            items, total_count = self._read_first_snapshot()
        except Exception as exc:
            self._record_failure(exc, operation="refresh")
            self._set_loading(False)
            return False

        self._replace_items(items, total_count)
        self._clear_error()
        self._emit_observable_changes(old_state)
        self._set_loading(False)
        return True

    @Slot(result=bool)
    def loadMore(self) -> bool:
        if self._loading or not self.get_has_more():
            return False
        self._set_loading(True)
        old_state = self._observable_state()
        try:
            self._ensure_repository_ready()
            if self._search_text:
                changed = self._append_next_search_page()
                self._clear_error()
                self._emit_observable_changes(old_state)
                self._set_loading(False)
                return changed
            current_total = self._repository.count_songs()
            if current_total != self._total_count:
                items, total_count = self._read_first_snapshot()
                self._replace_items(items, total_count)
                changed = True
            else:
                changed = self._append_next_page(current_total)
        except Exception as exc:
            self._record_failure(exc, operation="load more")
            self._set_loading(False)
            return False

        self._clear_error()
        self._emit_observable_changes(old_state)
        self._set_loading(False)
        return changed

    @Slot(str, result=bool)
    def setSearchText(self, search_text: str) -> bool:
        if not isinstance(search_text, str):
            self._record_failure(
                TypeError("search_text must be a string"),
                operation="set search text",
            )
            return False
        normalized = search_text.strip()
        if normalized == self._search_text:
            return False
        self._search_text = normalized
        self.searchTextChanged.emit()
        return self.refresh()

    @Slot(result=bool)
    def clearQuery(self) -> bool:
        return self.setSearchText("")

    @Slot(str, result=int)
    def indexOfPublicId(self, public_id: str) -> int:
        if not isinstance(public_id, str):
            return -1
        return self._rows_by_public_id.get(public_id, -1)

    @Slot(int, result=str)
    def getPublicId(self, row: int) -> str:
        if type(row) is not int or row < 0 or row >= len(self._items):
            return ""
        return self._items[row].song.public_id

    @Slot(int, result=str)
    def getStorageMode(self, row: int) -> str:
        if type(row) is not int or row < 0 or row >= len(self._items):
            return ""
        return self._items[row].song.storage_mode.value

    @Slot(int, result=bool)
    def isAudioMissing(self, row: int) -> bool:
        if type(row) is not int or row < 0 or row >= len(self._items):
            return False
        return self._items[row].audio_missing

    @Slot(int, result=str)
    def getTitle(self, row: int) -> str:
        if type(row) is not int or row < 0 or row >= len(self._items):
            return ""
        return self._items[row].song.metadata.title

    @Slot(str, result=bool)
    def reloadSong(self, public_id: str) -> bool:
        normalized_id = self._validated_public_id(public_id)
        if normalized_id is None:
            return False
        row = self._rows_by_public_id.get(normalized_id)
        if row is None or self._loading:
            return False

        self._set_loading(True)
        old_state = self._observable_state()
        try:
            self._ensure_repository_ready()
            song = self._repository.get_song(normalized_id)
            if song is None:
                total_count = self._repository.count_songs()
                self._remove_row(row)
                self._total_count = max(total_count, len(self._items))
                removed = True
                reloaded = False
            else:
                item = self._build_item(song)
                old_available = not self._items[row].audio_missing
                new_available = not item.audio_missing
                self._items[row] = item
                model_index = self.index(row, 0)
                self.dataChanged.emit(
                    model_index,
                    model_index,
                    _DATA_CHANGED_ROLES,
                )
                removed = False
                reloaded = True
        except Exception as exc:
            self._record_failure(exc, operation="reload a song")
            self._set_loading(False)
            return False

        self._clear_error()
        self._emit_observable_changes(old_state)
        if removed:
            self.songRemoved.emit(normalized_id)
        if reloaded:
            self.songReloaded.emit(normalized_id)
            if old_available != new_available:
                self.songAvailabilityChanged.emit(
                    normalized_id,
                    new_available,
                )
        self._set_loading(False)
        return True

    @Slot(str, result=bool)
    def removeSong(self, public_id: str) -> bool:
        """Synchronize a Repository deletion that already succeeded."""

        normalized_id = self._validated_public_id(public_id)
        if normalized_id is None or self._loading:
            return False

        self._set_loading(True)
        old_state = self._observable_state()
        try:
            self._ensure_repository_ready()
            total_count = self._repository.count_songs()
            row = self._rows_by_public_id.get(normalized_id)
            if row is None:
                removed = total_count < self._total_count
                self._total_count = max(total_count, len(self._items))
            else:
                self._remove_row(row)
                self._total_count = max(total_count, len(self._items))
                removed = True
        except Exception as exc:
            self._record_failure(exc, operation="synchronize a removal")
            self._set_loading(False)
            return False

        self._clear_error()
        self._emit_observable_changes(old_state)
        if removed:
            self.songRemoved.emit(normalized_id)
        self._set_loading(False)
        return removed

    def _ensure_repository_ready(self) -> None:
        if self._repository_ready:
            return
        self._repository.initialize()
        self._repository_ready = True

    def _read_first_snapshot(
        self,
    ) -> tuple[list[UserSongListItem], int]:
        if self._search_text:
            matches = self._search_results()
            songs = matches[: self._page_size]
            return [self._build_item(song) for song in songs], len(matches)
        total_count = self._repository.count_songs()
        songs = self._read_songs(offset=0, total_count=total_count)
        latest_total = self._repository.count_songs()
        if latest_total != total_count:
            total_count = latest_total
            songs = self._read_songs(offset=0, total_count=total_count)
        self._validate_page(songs, offset=0, total_count=total_count)
        return [self._build_item(song) for song in songs], total_count

    def _search_results(self) -> tuple[UserSong, ...]:
        matches = self._repository.search_songs(self._search_text)
        return tuple(
            sorted(
                matches,
                key=lambda song: (song.imported_at, song.public_id),
            )
        )

    def _append_next_search_page(self) -> bool:
        matches = self._search_results()
        total_count = len(matches)
        offset = len(self._items)
        if offset >= total_count:
            self._total_count = total_count
            return False
        songs = matches[offset : offset + self._page_size]
        known_ids = set(self._rows_by_public_id)
        page_ids = [song.public_id for song in songs]
        if len(page_ids) != len(set(page_ids)) or known_ids.intersection(page_ids):
            items, total = self._read_first_snapshot()
            self._replace_items(items, total)
            return True
        items = [self._build_item(song) for song in songs]
        if not items:
            return False
        first = len(self._items)
        last = first + len(items) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._items.extend(items)
        for row, item in enumerate(items, start=first):
            self._rows_by_public_id[item.song.public_id] = row
        self._total_count = total_count
        self.endInsertRows()
        return True

    def _read_songs(
        self,
        *,
        offset: int,
        total_count: int,
    ) -> tuple[UserSong, ...]:
        if offset >= total_count:
            return ()
        return self._repository.list_songs(
            offset=offset,
            limit=min(self._page_size, total_count - offset),
        )

    def _append_next_page(self, current_total: int) -> bool:
        offset = len(self._items)
        if offset >= current_total:
            self._total_count = current_total
            return True

        songs = self._read_songs(
            offset=offset,
            total_count=current_total,
        )
        latest_total = self._repository.count_songs()
        known_ids = set(self._rows_by_public_id)
        page_ids = [song.public_id for song in songs]
        has_duplicate = (
            len(page_ids) != len(set(page_ids))
            or bool(known_ids.intersection(page_ids))
        )
        if latest_total != current_total or has_duplicate:
            items, total_count = self._read_first_snapshot()
            self._replace_items(items, total_count)
            return True

        self._validate_page(
            songs,
            offset=offset,
            total_count=current_total,
        )
        items = [self._build_item(song) for song in songs]
        if not items:
            first_items, total_count = self._read_first_snapshot()
            self._replace_items(first_items, total_count)
            return True

        first = len(self._items)
        last = first + len(items) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._items.extend(items)
        for row, item in enumerate(items, start=first):
            self._rows_by_public_id[item.song.public_id] = row
        self._total_count = latest_total
        self.endInsertRows()
        return True

    @staticmethod
    def _validate_page(
        songs: tuple[UserSong, ...],
        *,
        offset: int,
        total_count: int,
    ) -> None:
        if type(songs) is not tuple or any(
            not isinstance(song, UserSong) for song in songs
        ):
            raise TypeError("the user-song page must be a tuple of UserSong")
        if offset < total_count and not songs:
            raise UserLibraryDatabaseError(
                "User-song paging returned no rows before the total."
            )
        if offset + len(songs) > total_count:
            raise UserLibraryDatabaseError(
                "User-song paging exceeded the reported total."
            )
        public_ids = [song.public_id for song in songs]
        if len(public_ids) != len(set(public_ids)):
            raise UserLibraryDatabaseError(
                "User-song paging returned duplicate identities."
            )

    def _build_item(self, song: UserSong) -> UserSongListItem:
        audio_path: Path | None
        try:
            audio_path = self._repository.resolve_audio_path(song)
        except (OSError, RuntimeError, ValueError, UserSongPathError):
            self._logger.warning(
                "User-song audio path could not be resolved: public_id=%s",
                song.public_id,
                exc_info=True,
            )
            audio_path = None
            audio_missing = True
        else:
            audio_missing = not self._is_regular_file(audio_path)

        artwork_path: Path | None = None
        artwork_missing = False
        try:
            artwork = self._repository.get_artwork(song.public_id)
            if artwork is not None:
                artwork_path = self._repository.resolve_managed_asset_path(
                    artwork.relative_path
                )
                artwork_missing = not self._is_regular_file(artwork_path)
        except (OSError, RuntimeError, ValueError, UserSongPathError):
            self._logger.warning(
                "User-song artwork path could not be resolved: public_id=%s",
                song.public_id,
                exc_info=True,
            )
            artwork_path = None
            artwork_missing = True

        return UserSongListItem(
            song=song,
            track_ref=TrackRef.user(song.public_id),
            resolved_audio_path=audio_path,
            resolved_artwork_path=artwork_path,
            audio_missing=audio_missing,
            artwork_missing=artwork_missing,
        )

    @staticmethod
    def _is_regular_file(path: Path) -> bool:
        try:
            return path.is_file()
        except OSError:
            return False

    @staticmethod
    def _media_name(item: UserSongListItem) -> str:
        if item.resolved_audio_path is not None:
            return item.resolved_audio_path.name
        if item.song.reference_path is not None:
            return item.song.reference_path.name
        if item.song.managed_relative_path is not None:
            return item.song.managed_relative_path.name
        return ""

    def _replace_items(
        self,
        items: list[UserSongListItem],
        total_count: int,
    ) -> None:
        self.beginResetModel()
        self._items = items
        self._total_count = max(total_count, len(items))
        self._rebuild_row_index()
        self.endResetModel()

    def _remove_row(self, row: int) -> None:
        self.beginRemoveRows(QModelIndex(), row, row)
        self._items.pop(row)
        self._rebuild_row_index(start=row)
        self.endRemoveRows()

    def _rebuild_row_index(self, *, start: int = 0) -> None:
        if start <= 0:
            self._rows_by_public_id = {
                item.song.public_id: row
                for row, item in enumerate(self._items)
            }
            return
        for public_id, row in tuple(self._rows_by_public_id.items()):
            if row >= start:
                del self._rows_by_public_id[public_id]
        for row in range(start, len(self._items)):
            self._rows_by_public_id[self._items[row].song.public_id] = row

    def _validated_public_id(self, public_id: str) -> str | None:
        try:
            return normalize_public_id(public_id)
        except (TypeError, ValueError) as exc:
            self._record_failure(exc, operation="validate a public ID")
            return None

    def _record_failure(self, error: Exception, *, operation: str) -> None:
        code, message = self._error_for(error)
        self._logger.exception(
            "UserSongListModel could not %s",
            operation,
            exc_info=error,
        )
        self._set_error(code, message)

    @staticmethod
    def _error_for(
        error: Exception,
    ) -> tuple[UserSongListErrorCode, str]:
        if isinstance(error, (TypeError, ValueError)):
            return (
                UserSongListErrorCode.INVALID_QUERY,
                "The user-library request is invalid.",
            )
        if isinstance(error, UserLibraryDatabaseCorruptError):
            return (
                UserSongListErrorCode.DATABASE_CORRUPT,
                "The user library database is damaged.",
            )
        if isinstance(error, UserSongPathError):
            return (
                UserSongListErrorCode.PATH_RESOLUTION_ERROR,
                "A user-song path could not be resolved safely.",
            )
        if isinstance(
            error,
            (UserLibraryDatabaseError, UserLibrarySchemaError, UserLibraryError),
        ):
            return (
                UserSongListErrorCode.DATABASE_ERROR,
                "The user library could not be read.",
            )
        return (
            UserSongListErrorCode.UNKNOWN_ERROR,
            "The user library is temporarily unavailable.",
        )

    def _set_loading(self, value: bool) -> None:
        if value == self._loading:
            return
        self._loading = value
        self.loadingChanged.emit()

    def _clear_error(self) -> None:
        self._set_error(UserSongListErrorCode.NO_ERROR, "")

    def _set_error(
        self,
        code: UserSongListErrorCode,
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
        for old_value, new_value, signal in zip(
            old_state,
            new_state,
            signals,
            strict=True,
        ):
            if old_value != new_value:
                signal.emit()
