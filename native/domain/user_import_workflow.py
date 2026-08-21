from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .song import TemporarySong
from .user_library import UserSongStorageMode


class ImportWorkflowState(str, Enum):
    IDLE = "idle"
    SELECTING = "selecting"
    INSPECTING = "inspecting"
    PREVIEW = "preview"
    IMPORTING = "importing"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"


class ImportPreviewStatus(str, Enum):
    WAITING = "waiting"
    CHECKING = "checking"
    IMPORTABLE = "importable"
    LIBRARY_DUPLICATE = "library_duplicate"
    BATCH_DUPLICATE = "batch_duplicate"
    UNSUPPORTED_FORMAT = "unsupported_format"
    UNREADABLE = "unreadable"
    METADATA_FAILED = "metadata_failed"
    INVALID_PATH = "invalid_path"
    CHECK_FAILED = "check_failed"


class ImportResultCategory(str, Enum):
    IMPORTED = "imported"
    EXISTING = "existing"
    BATCH_DUPLICATE = "batch_duplicate"
    USER_EXCLUDED = "user_excluded"
    UNSUPPORTED_FORMAT = "unsupported_format"
    READ_FAILED = "read_failed"
    COPY_FAILED = "copy_failed"
    DATABASE_FAILED = "database_failed"
    CANCELLED = "cancelled"
    CHECK_FAILED = "check_failed"


@dataclass(frozen=True, slots=True)
class ImportPreviewItem:
    display_name: str
    format_name: str
    storage_mode: UserSongStorageMode
    status: ImportPreviewStatus
    title: str = ""
    artist: str = ""
    album: str = ""
    duration_ms: int = 0
    reason: str = ""
    included: bool = True
    temporary_song: TemporarySong | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.display_name, str) or not self.display_name:
            raise ValueError("display_name must be non-empty text")
        if not isinstance(self.format_name, str):
            raise TypeError("format_name must be text")
        if not isinstance(self.storage_mode, UserSongStorageMode):
            raise TypeError("storage_mode must be UserSongStorageMode")
        if not isinstance(self.status, ImportPreviewStatus):
            raise TypeError("status must be ImportPreviewStatus")
        for field_name in ("title", "artist", "album", "reason"):
            if not isinstance(getattr(self, field_name), str):
                raise TypeError(f"{field_name} must be text")
        if type(self.duration_ms) is not int or self.duration_ms < 0:
            raise ValueError("duration_ms must be a non-negative integer")
        if type(self.included) is not bool:
            raise TypeError("included must be bool")
        if self.temporary_song is not None and not isinstance(
            self.temporary_song,
            TemporarySong,
        ):
            raise TypeError("temporary_song must be TemporarySong or None")
        if self.importable and self.temporary_song is None:
            raise ValueError("an importable preview item requires a song")
        if not self.importable and self.included:
            object.__setattr__(self, "included", False)

    @property
    def importable(self) -> bool:
        return self.status is ImportPreviewStatus.IMPORTABLE


@dataclass(frozen=True, slots=True)
class ImportResultEntry:
    display_name: str
    category: ImportResultCategory
    message: str

    def __post_init__(self) -> None:
        if not isinstance(self.display_name, str) or not self.display_name:
            raise ValueError("display_name must be non-empty text")
        if not isinstance(self.category, ImportResultCategory):
            raise TypeError("category must be ImportResultCategory")
        if not isinstance(self.message, str) or not self.message:
            raise ValueError("message must be non-empty text")
