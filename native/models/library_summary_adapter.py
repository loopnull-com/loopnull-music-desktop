from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Property, Signal, Slot

from native.models.favorite_song_list_model import FavoriteSongListModel
from native.models.recent_song_list_model import RecentSongListModel
from native.models.temporary_song_list_model import TemporarySongListModel
from native.models.user_song_list_model import UserSongListModel
from native.repositories.user_library import UserLibraryRepository
from native.repositories.user_state import UserStateRepository


class LibrarySummaryAdapter(QObject):
    """Small read-only aggregate used by the formal home page."""

    summaryChanged = Signal()
    loadingChanged = Signal()
    errorChanged = Signal()
    errorMessageChanged = Signal()

    def __init__(
        self,
        user_repository: UserLibraryRepository,
        state_repository: UserStateRepository,
        user_songs_model: UserSongListModel,
        temporary_songs_model: TemporarySongListModel,
        favorite_songs_model: FavoriteSongListModel,
        recent_songs_model: RecentSongListModel,
        *,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._user_repository = user_repository
        self._state_repository = state_repository
        self._user_songs_model = user_songs_model
        self._temporary_songs_model = temporary_songs_model
        self._favorite_songs_model = favorite_songs_model
        self._recent_songs_model = recent_songs_model
        self._logger = logger or logging.getLogger(__name__)
        self._user_count = 0
        self._favorite_count = 0
        self._recent_count = 0
        self._loading = False
        self._error = False
        self._error_message = ""

        for signal in (
            user_songs_model.totalCountChanged,
            favorite_songs_model.totalCountChanged,
            recent_songs_model.totalCountChanged,
        ):
            signal.connect(self.refresh)
        temporary_songs_model.countChanged.connect(self.summaryChanged.emit)

    def get_all_song_count(self) -> int:
        return self._user_count + self._temporary_songs_model.get_count()

    allSongCount = Property(
        int,
        get_all_song_count,
        notify=summaryChanged,
        final=True,
    )

    def get_user_song_count(self) -> int:
        return self._user_count

    userSongCount = Property(
        int,
        get_user_song_count,
        notify=summaryChanged,
        final=True,
    )

    def get_temporary_song_count(self) -> int:
        return self._temporary_songs_model.get_count()

    temporarySongCount = Property(
        int,
        get_temporary_song_count,
        notify=summaryChanged,
        final=True,
    )

    def get_favorite_count(self) -> int:
        return self._favorite_count

    favoriteCount = Property(
        int,
        get_favorite_count,
        notify=summaryChanged,
        final=True,
    )

    def get_recent_count(self) -> int:
        return self._recent_count

    recentCount = Property(
        int,
        get_recent_count,
        notify=summaryChanged,
        final=True,
    )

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

    @Slot(result=bool)
    def refresh(self) -> bool:
        if self._loading:
            return False
        self._set_loading(True)
        old_counts = (
            self._user_count,
            self._favorite_count,
            self._recent_count,
        )
        try:
            if not self._user_repository.initialized:
                self._user_repository.initialize()
            if not self._state_repository.initialized:
                self._state_repository.initialize()
            self._user_count = self._user_repository.count_songs()
            self._favorite_count = self._state_repository.count_favorites()
            self._recent_count = self._state_repository.count_recent_tracks()
        except Exception as exc:
            self._logger.exception("Could not refresh library summary", exc_info=exc)
            self._set_error(True, "曲库概况暂时无法读取。")
            return False
        finally:
            self._set_loading(False)
        self._set_error(False, "")
        if old_counts != (
            self._user_count,
            self._favorite_count,
            self._recent_count,
        ):
            self.summaryChanged.emit()
        return True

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
