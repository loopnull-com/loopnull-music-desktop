from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject

from native.core.config import WindowSettings
from native.controllers.external_input import (
    ExternalInputController,
    FileDialogAdapter,
    NativeFileDialogAdapter,
)
from native.controllers.import_controller import (
    ImportController,
    ImportDialogAdapter,
)
from native.controllers.navigation import NavigationController
from native.controllers.playback import PlaybackController
from native.controllers.favorite_actions import FavoriteActionAdapter
from native.core.paths import PathLayout
from native.domain.media_identity import TrackRef
from native.models.favorite_song_list_model import FavoriteSongListModel
from native.models.favorite_status_adapter import FavoriteStatusAdapter
from native.models.library_summary_adapter import LibrarySummaryAdapter
from native.models.queue_list_model import QueueListModel
from native.models.recent_song_list_model import RecentSongListModel
from native.models.temporary_song_list_model import TemporarySongListModel
from native.models.unified_song_list_model import UnifiedSongListModel
from native.models.user_song_list_model import UserSongListModel
from native.repositories.user_library import UserLibraryRepository
from native.repositories.user_state import UserStateRepository
from native.services.application_window_state import ApplicationWindowStateService
from native.services.mp3_metadata import AudioMetadataReader, Mp3MetadataReader
from native.services.playback import PlaybackService
from native.services.playback_engagement import PlaybackEngagementTracker
from native.services.playback_items import PlaybackItemFactory
from native.services.playback_session import PlaybackSessionService
from native.services.queue import QueueService
from native.services.queue_playback import QueuePlaybackCoordinator
from native.services.temporary_song_session import TemporarySongSession
from native.services.user_import import UserImportService
from native.services.unified_library import UnifiedLibraryService
from native.services.user_state import UserStateService

EXTERNAL_INPUT_CONTROLLER_CONTEXT_PROPERTY: Final = "externalInputController"
TEMPORARY_SONGS_MODEL_CONTEXT_PROPERTY: Final = "temporarySongsModel"
USER_SONGS_MODEL_CONTEXT_PROPERTY: Final = "userSongsModel"
PLAYBACK_CONTROLLER_CONTEXT_PROPERTY: Final = "playbackController"
UNIFIED_SONGS_MODEL_CONTEXT_PROPERTY: Final = "unifiedSongsModel"
NAVIGATION_CONTROLLER_CONTEXT_PROPERTY: Final = "navigationController"
FAVORITE_SONGS_MODEL_CONTEXT_PROPERTY: Final = "favoriteSongsModel"
RECENT_SONGS_MODEL_CONTEXT_PROPERTY: Final = "recentSongsModel"
LIBRARY_SUMMARY_CONTEXT_PROPERTY: Final = "librarySummary"
FAVORITE_STATUS_CONTEXT_PROPERTY: Final = "favoriteStatus"
IMPORT_CONTROLLER_CONTEXT_PROPERTY: Final = "importController"
QUEUE_MODEL_CONTEXT_PROPERTY: Final = "queueModel"
FAVORITE_ACTIONS_CONTEXT_PROPERTY: Final = "favoriteActions"


@dataclass(frozen=True, slots=True)
class NativeApplicationContext:
    """Strong references for formal native data-layer composition."""

    user_library_repository: UserLibraryRepository
    user_state_repository: UserStateRepository
    temporary_song_session: TemporarySongSession
    temporary_songs_model: TemporarySongListModel
    user_songs_model: UserSongListModel
    unified_library_service: UnifiedLibraryService
    unified_songs_model: UnifiedSongListModel
    favorite_songs_model: FavoriteSongListModel
    recent_songs_model: RecentSongListModel
    library_summary: LibrarySummaryAdapter
    favorite_status: FavoriteStatusAdapter
    favorite_actions: FavoriteActionAdapter
    queue_model: QueueListModel
    metadata_reader: AudioMetadataReader
    user_import_service: UserImportService
    import_controller: ImportController
    external_input_controller: ExternalInputController
    file_dialog_adapter: FileDialogAdapter
    playback_item_factory: PlaybackItemFactory
    playback_service: PlaybackService
    user_state_service: UserStateService
    playback_session_service: PlaybackSessionService
    application_window_state_service: ApplicationWindowStateService
    navigation_controller: NavigationController
    playback_engagement_tracker: PlaybackEngagementTracker
    queue_service: QueueService
    queue_playback_coordinator: QueuePlaybackCoordinator
    playback_controller: PlaybackController


def create_application_context(
    layout: PathLayout,
    *,
    invocation_working_directory: Path,
    window_settings: WindowSettings,
    parent: QObject | None = None,
    logger: logging.Logger | None = None,
    file_dialog_adapter: FileDialogAdapter | None = None,
    import_dialog_adapter: ImportDialogAdapter | None = None,
    metadata_reader: AudioMetadataReader | None = None,
) -> NativeApplicationContext:
    if not isinstance(layout, PathLayout):
        raise TypeError("layout must be a PathLayout")
    if not isinstance(invocation_working_directory, Path):
        raise TypeError("invocation_working_directory must be a Path")
    if not isinstance(window_settings, WindowSettings):
        raise TypeError("window_settings must be WindowSettings")

    active_logger = logger or logging.getLogger(__name__)
    user_library_repository = UserLibraryRepository(
        layout,
        logger=active_logger.getChild("user_library"),
    )
    user_state_repository = UserStateRepository(
        layout,
        logger=active_logger.getChild("user_state"),
    )
    user_state_repository.initialize()
    application_window_state_service = ApplicationWindowStateService(
        user_state_repository,
        window_settings,
        logger=active_logger.getChild("application_window_state"),
        parent=parent,
    )
    navigation_controller = NavigationController(
        application_window_state_service,
        logger=active_logger.getChild("navigation"),
        parent=parent,
    )
    temporary_session = TemporarySongSession()
    temporary_model = TemporarySongListModel(parent=parent)
    user_songs_model = UserSongListModel(
        user_library_repository,
        logger=active_logger.getChild("user_songs_model"),
        parent=parent,
    )
    user_songs_model.refresh()
    unified_library_service = UnifiedLibraryService(
        user_library_repository,
        temporary_session,
        logger=active_logger.getChild("unified_library"),
    )
    unified_songs_model = UnifiedSongListModel(
        unified_library_service,
        logger=active_logger.getChild("unified_songs_model"),
        parent=parent,
    )
    unified_songs_model.refresh()
    favorite_songs_model = FavoriteSongListModel(
        user_state_repository,
        unified_library_service,
        logger=active_logger.getChild("favorite_songs_model"),
        parent=parent,
    )
    favorite_songs_model.refresh()
    recent_songs_model = RecentSongListModel(
        user_state_repository,
        unified_library_service,
        logger=active_logger.getChild("recent_songs_model"),
        parent=parent,
    )
    recent_songs_model.refresh()
    favorite_status = FavoriteStatusAdapter(
        user_state_repository,
        logger=active_logger.getChild("favorite_status"),
        parent=parent,
    )
    favorite_status.refresh()
    library_summary = LibrarySummaryAdapter(
        user_library_repository,
        user_state_repository,
        user_songs_model,
        temporary_model,
        favorite_songs_model,
        recent_songs_model,
        logger=active_logger.getChild("library_summary"),
        parent=parent,
    )
    library_summary.refresh()
    temporary_session.add_change_listener(
        unified_songs_model.synchronizeTemporaryChange
    )
    temporary_session.add_change_listener(
        temporary_model.synchronizeSessionChange
    )

    def reload_user_track(public_id: str, *unused: object) -> None:
        try:
            track_key = TrackRef.user(public_id).canonical_key
        except (TypeError, ValueError):
            active_logger.exception(
                "Could not synchronize an invalid user-song identity"
            )
            return
        unified_songs_model.reloadTrack(track_key)

    user_songs_model.songRemoved.connect(reload_user_track)
    user_songs_model.songReloaded.connect(reload_user_track)
    user_songs_model.songAvailabilityChanged.connect(reload_user_track)
    dialog_adapter = file_dialog_adapter or NativeFileDialogAdapter()
    active_metadata_reader = (
        Mp3MetadataReader(logger=active_logger.getChild("mp3_metadata"))
        if metadata_reader is None
        else metadata_reader
    )
    user_import_service = UserImportService(
        layout,
        user_library_repository,
        active_metadata_reader,
        logger=active_logger.getChild("user_import"),
    )
    import_controller = ImportController(
        user_import_service,
        user_library_repository,
        active_metadata_reader,
        user_songs_model,
        unified_songs_model,
        library_summary,
        favorite_songs_model,
        recent_songs_model,
        dialog_adapter=import_dialog_adapter,
        logger=active_logger.getChild("import_controller"),
        parent=parent,
    )
    external_input_controller = ExternalInputController(
        temporary_session,
        temporary_model,
        invocation_working_directory=invocation_working_directory,
        metadata_reader=active_metadata_reader,
        dialog_adapter=dialog_adapter,
        logger=active_logger.getChild("external_input"),
        parent=parent,
    )
    playback_service = PlaybackService(
        logger=active_logger.getChild("playback_service"),
        parent=parent,
    )
    queue_service = QueueService(
        logger=active_logger.getChild("queue_service"),
        parent=parent,
    )
    queue_model = QueueListModel(
        queue_service,
        unified_library_service,
        logger=active_logger.getChild("queue_model"),
        parent=parent,
    )

    def refresh_queue_user_track(public_id: str, *unused: object) -> None:
        try:
            queue_model.refreshTrack(TrackRef.user(public_id).canonical_key)
        except (TypeError, ValueError):
            active_logger.exception(
                "Could not refresh queue display for an invalid user song"
            )

    user_songs_model.songRemoved.connect(refresh_queue_user_track)
    user_songs_model.songReloaded.connect(refresh_queue_user_track)
    user_songs_model.songAvailabilityChanged.connect(refresh_queue_user_track)
    queue_playback_coordinator = QueuePlaybackCoordinator(
        queue_service,
        playback_service,
        logger=active_logger.getChild("queue_playback"),
        parent=parent,
    )
    playback_item_factory = PlaybackItemFactory(
        temporary_session,
        user_library_repository,
    )
    playback_session_service = PlaybackSessionService(
        user_state_repository,
        queue_service,
        playback_service,
        queue_playback_coordinator,
        playback_item_factory,
        logger=active_logger.getChild("playback_session"),
        parent=parent,
    )
    user_state_service = UserStateService(
        user_state_repository,
        playback_service,
        logger=active_logger.getChild("user_state_service"),
        parent=parent,
    )
    user_state_service.favoriteChanged.connect(
        favorite_songs_model.synchronizeFavoriteChange
    )
    user_state_service.favoriteChanged.connect(
        favorite_status.synchronizeFavoriteChange
    )
    user_state_service.recentPlayChanged.connect(
        recent_songs_model.synchronizeRecentPlayChange
    )
    user_state_service.playCountChanged.connect(
        recent_songs_model.synchronizePlayCountChange
    )
    favorite_actions = FavoriteActionAdapter(
        user_state_service,
        favorite_status,
        logger=active_logger.getChild("favorite_actions"),
        parent=parent,
    )
    playback_controller = PlaybackController(
        playback_service,
        playback_item_factory,
        queue_service,
        queue_playback_coordinator,
        logger=active_logger.getChild("playback_controller"),
        parent=parent,
    )
    return NativeApplicationContext(
        user_library_repository=user_library_repository,
        user_state_repository=user_state_repository,
        temporary_song_session=temporary_session,
        temporary_songs_model=temporary_model,
        user_songs_model=user_songs_model,
        unified_library_service=unified_library_service,
        unified_songs_model=unified_songs_model,
        favorite_songs_model=favorite_songs_model,
        recent_songs_model=recent_songs_model,
        library_summary=library_summary,
        favorite_status=favorite_status,
        favorite_actions=favorite_actions,
        queue_model=queue_model,
        metadata_reader=active_metadata_reader,
        user_import_service=user_import_service,
        import_controller=import_controller,
        external_input_controller=external_input_controller,
        file_dialog_adapter=dialog_adapter,
        playback_item_factory=playback_item_factory,
        playback_service=playback_service,
        user_state_service=user_state_service,
        playback_session_service=playback_session_service,
        application_window_state_service=application_window_state_service,
        navigation_controller=navigation_controller,
        playback_engagement_tracker=(
            user_state_service.engagement_tracker
        ),
        queue_service=queue_service,
        queue_playback_coordinator=queue_playback_coordinator,
        playback_controller=playback_controller,
    )
