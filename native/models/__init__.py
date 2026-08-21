"""Qt model package boundary for formal native QML data."""

from .favorite_song_list_model import FavoriteSongListModel, FavoriteSongRole
from .favorite_status_adapter import FavoriteStatusAdapter
from .library_summary_adapter import LibrarySummaryAdapter
from .import_batch_preview_model import ImportBatchPreviewModel, ImportPreviewRole
from .import_result_model import ImportResultModel, ImportResultRole
from .recent_song_list_model import RecentSongListModel, RecentSongRole
from .temporary_song_list_model import (
    TemporarySongListModel,
    TemporarySongRole,
)
from .user_song_list_model import (
    DEFAULT_USER_SONG_PAGE_SIZE,
    UserSongListErrorCode,
    UserSongListModel,
    UserSongRole,
)
from .unified_song_list_model import UnifiedSongListModel, UnifiedSongRole
from .queue_list_model import QueueListModel, QueueListRole

__all__ = [
    "DEFAULT_USER_SONG_PAGE_SIZE",
    "FavoriteSongListModel",
    "FavoriteSongRole",
    "FavoriteStatusAdapter",
    "LibrarySummaryAdapter",
    "ImportBatchPreviewModel",
    "ImportPreviewRole",
    "ImportResultModel",
    "ImportResultRole",
    "QueueListModel",
    "QueueListRole",
    "RecentSongListModel",
    "RecentSongRole",
    "TemporarySongListModel",
    "TemporarySongRole",
    "UserSongListErrorCode",
    "UserSongListModel",
    "UserSongRole",
    "UnifiedSongListModel",
    "UnifiedSongRole",
]
