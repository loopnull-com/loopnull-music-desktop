"""Service package boundary for formal native business rules."""

from .application_window_state import (
    WINDOW_STATE_SAVE_DEBOUNCE_MS,
    ApplicationWindowStateService,
)
from .external_audio import (
    SUPPORTED_EXTERNAL_AUDIO_EXTENSIONS,
    parse_positional_file_arguments,
    resolve_external_directory,
    resolve_external_file,
    resolve_external_files,
    resolve_inputs,
    temporary_song_identity,
)
from .file_fingerprint import (
    FILE_STREAM_CHUNK_SIZE,
    SHA256_ALGORITHM,
    FileCopyResult,
    FileFingerprintReadError,
    FileTransferCancelled,
    ManagedCopyError,
    copy_file_with_sha256,
    hash_file_sha256,
)
from .mp3_metadata import (
    MAX_ID3_TAG_BYTES,
    AudioMetadataReader,
    Mp3MetadataReader,
)
from .playback_items import (
    PlaybackItemAdapterError,
    PlaybackItemAdapterErrorCode,
    PlaybackItemFactory,
)
from .playback_engagement import (
    MAX_ACCUMULATION_STEP_MS,
    TRACKER_TICK_INTERVAL_MS,
    PlaybackEngagementTracker,
    playback_count_threshold_ms,
)
from .playback_session import (
    POSITION_CHECKPOINT_INTERVAL_MS,
    POSITION_RESTORE_TIMEOUT_MS,
    SESSION_SAVE_DEBOUNCE_MS,
    PlaybackSessionRestoreState,
    PlaybackSessionService,
)
from .queue import QueueIdGenerationError, QueueService
from .queue_playback import (
    DEFAULT_PREVIOUS_RESTART_THRESHOLD_MS,
    QueuePlaybackCoordinator,
)
from .temporary_song_session import (
    SessionMergeResult,
    TemporarySongSession,
    TemporarySongSessionChange,
    TemporarySongSessionChangeKind,
)
from .user_import import UserImportService
from .unified_library import UnifiedLibraryService
from .user_state import UserStateService

__all__ = [
    "ApplicationWindowStateService",
    "AudioMetadataReader",
    "copy_file_with_sha256",
    "FILE_STREAM_CHUNK_SIZE",
    "FileCopyResult",
    "FileFingerprintReadError",
    "FileTransferCancelled",
    "hash_file_sha256",
    "MAX_ID3_TAG_BYTES",
    "Mp3MetadataReader",
    "ManagedCopyError",
    "PlaybackItemAdapterError",
    "PlaybackItemAdapterErrorCode",
    "PlaybackItemFactory",
    "PlaybackEngagementTracker",
    "PlaybackSessionRestoreState",
    "PlaybackSessionService",
    "POSITION_CHECKPOINT_INTERVAL_MS",
    "POSITION_RESTORE_TIMEOUT_MS",
    "SESSION_SAVE_DEBOUNCE_MS",
    "MAX_ACCUMULATION_STEP_MS",
    "QueueIdGenerationError",
    "QueuePlaybackCoordinator",
    "QueueService",
    "SessionMergeResult",
    "SHA256_ALGORITHM",
    "SUPPORTED_EXTERNAL_AUDIO_EXTENSIONS",
    "parse_positional_file_arguments",
    "resolve_external_directory",
    "resolve_external_file",
    "resolve_external_files",
    "resolve_inputs",
    "temporary_song_identity",
    "TemporarySongSession",
    "TemporarySongSessionChange",
    "TemporarySongSessionChangeKind",
    "TRACKER_TICK_INTERVAL_MS",
    "UserImportService",
    "UnifiedLibraryService",
    "UserStateService",
    "playback_count_threshold_ms",
    "DEFAULT_PREVIOUS_RESTART_THRESHOLD_MS",
    "WINDOW_STATE_SAVE_DEBOUNCE_MS",
]
