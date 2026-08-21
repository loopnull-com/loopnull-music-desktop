from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .media_identity import MediaSource
from .song import SongAvailability, TemporarySong
from .user_library import UserSongStorageMode, normalize_public_id


class ImportItemStatus(str, Enum):
    IMPORTED = "imported"
    DUPLICATE_LOCATION = "duplicate_location"
    DUPLICATE_FINGERPRINT = "duplicate_fingerprint"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ImportFailureReason(str, Enum):
    SOURCE_NOT_FOUND = "source_not_found"
    SOURCE_NOT_A_FILE = "source_not_a_file"
    SOURCE_CHANGED = "source_changed"
    SOURCE_UNREADABLE = "source_unreadable"
    INVALID_TEMPORARY_SONG = "invalid_temporary_song"
    FINGERPRINT_FAILED = "fingerprint_failed"
    COPY_FAILED = "copy_failed"
    ARTWORK_WRITE_FAILED = "artwork_write_failed"
    DATABASE_FAILED = "database_failed"
    PATH_CONFLICT = "path_conflict"
    CANCELLED = "cancelled"
    INTERNAL_ERROR = "internal_error"


class ImportPhase(str, Enum):
    VALIDATING = "validating"
    HASHING = "hashing"
    COPYING = "copying"
    WRITING_ARTWORK = "writing_artwork"
    COMMITTING = "committing"
    COMPLETED = "completed"


@dataclass(frozen=True, slots=True)
class UserImportRequest:
    songs: tuple[TemporarySong, ...]
    storage_mode: UserSongStorageMode

    def __post_init__(self) -> None:
        if type(self.songs) is not tuple:
            raise TypeError("songs must be a tuple")
        if not self.songs:
            raise ValueError("songs must not be empty")
        if not isinstance(self.storage_mode, UserSongStorageMode):
            raise TypeError("storage_mode must be UserSongStorageMode")
        for song in self.songs:
            if not isinstance(song, TemporarySong):
                raise TypeError("songs must contain only TemporarySong values")
            if song.metadata is None:
                raise ValueError(
                    "every temporary song must carry inspected audio metadata"
                )
            if song.availability is not SongAvailability.AVAILABLE:
                raise ValueError("every temporary song must be available")
            if song.source is not MediaSource.TEMPORARY:
                raise ValueError(
                    "every temporary song must use the temporary source"
                )


@dataclass(frozen=True, slots=True)
class ImportItemResult:
    temporary_identity: str
    source_path: Path
    status: ImportItemStatus
    public_id: str | None = None
    existing_public_ids: tuple[str, ...] = ()
    failure_reason: ImportFailureReason | None = None
    message: str = ""

    def __post_init__(self) -> None:
        if (
            not isinstance(self.temporary_identity, str)
            or not self.temporary_identity.strip()
        ):
            raise ValueError("temporary_identity must be non-empty text")
        if not isinstance(self.source_path, Path):
            raise TypeError("source_path must be a Path")
        if not self.source_path.is_absolute():
            raise ValueError("source_path must be absolute")
        if not isinstance(self.status, ImportItemStatus):
            raise TypeError("status must be ImportItemStatus")
        if self.public_id is not None:
            normalize_public_id(self.public_id)
        if type(self.existing_public_ids) is not tuple:
            raise TypeError("existing_public_ids must be a tuple")
        for public_id in self.existing_public_ids:
            normalize_public_id(public_id)
        if len(set(self.existing_public_ids)) != len(
            self.existing_public_ids
        ):
            raise ValueError("existing_public_ids must not contain duplicates")
        if self.failure_reason is not None and not isinstance(
            self.failure_reason,
            ImportFailureReason,
        ):
            raise TypeError("failure_reason must be ImportFailureReason or None")
        if not isinstance(self.message, str) or not self.message.strip():
            raise ValueError("message must be non-empty text")

        if self.status is ImportItemStatus.IMPORTED:
            if self.public_id is None:
                raise ValueError("an imported result requires public_id")
            if self.failure_reason is not None or self.existing_public_ids:
                raise ValueError(
                    "an imported result cannot contain duplicate/failure data"
                )
        elif self.status in {
            ImportItemStatus.DUPLICATE_LOCATION,
            ImportItemStatus.DUPLICATE_FINGERPRINT,
        }:
            if self.public_id is not None or self.failure_reason is not None:
                raise ValueError(
                    "a duplicate result cannot contain success/failure data"
                )
        elif self.status is ImportItemStatus.CANCELLED:
            if (
                self.public_id is not None
                or self.existing_public_ids
                or self.failure_reason is not ImportFailureReason.CANCELLED
            ):
                raise ValueError(
                    "a cancelled result requires only the cancelled reason"
                )
        elif self.status is ImportItemStatus.FAILED:
            if (
                self.public_id is not None
                or self.existing_public_ids
                or self.failure_reason is None
            ):
                raise ValueError("a failed result requires one failure reason")


@dataclass(frozen=True, slots=True)
class ImportBatchResult:
    items: tuple[ImportItemResult, ...]
    was_cancelled: bool = False

    def __post_init__(self) -> None:
        if type(self.items) is not tuple or any(
            not isinstance(item, ImportItemResult) for item in self.items
        ):
            raise TypeError("items must be a tuple of ImportItemResult")
        if type(self.was_cancelled) is not bool:
            raise TypeError("was_cancelled must be bool")
        has_cancelled_item = any(
            item.status is ImportItemStatus.CANCELLED for item in self.items
        )
        if has_cancelled_item != self.was_cancelled:
            raise ValueError(
                "was_cancelled must match the presence of cancelled items"
            )

    @property
    def imported_count(self) -> int:
        return self._count(ImportItemStatus.IMPORTED)

    @property
    def duplicate_count(self) -> int:
        return sum(
            item.status
            in {
                ImportItemStatus.DUPLICATE_LOCATION,
                ImportItemStatus.DUPLICATE_FINGERPRINT,
            }
            for item in self.items
        )

    @property
    def failed_count(self) -> int:
        return self._count(ImportItemStatus.FAILED)

    @property
    def cancelled_count(self) -> int:
        return self._count(ImportItemStatus.CANCELLED)

    @property
    def total_count(self) -> int:
        return len(self.items)

    def _count(self, status: ImportItemStatus) -> int:
        return sum(item.status is status for item in self.items)


@dataclass(frozen=True, slots=True)
class ImportProgress:
    total_items: int
    completed_items: int
    current_index: int
    current_name: str
    phase: ImportPhase
    current_bytes: int
    current_total_bytes: int

    def __post_init__(self) -> None:
        for field_name in (
            "total_items",
            "completed_items",
            "current_index",
            "current_bytes",
            "current_total_bytes",
        ):
            value = getattr(self, field_name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field_name} must be non-negative integer")
        if self.total_items <= 0:
            raise ValueError("total_items must be positive")
        if self.completed_items > self.total_items:
            raise ValueError("completed_items exceeds total_items")
        if self.current_index >= self.total_items:
            raise ValueError("current_index is outside the batch")
        if self.current_bytes > self.current_total_bytes:
            raise ValueError("current_bytes exceeds current_total_bytes")
        if not isinstance(self.current_name, str):
            raise TypeError("current_name must be a string")
        if not isinstance(self.phase, ImportPhase):
            raise TypeError("phase must be ImportPhase")


class ImportRecoveryStatus(str, Enum):
    RECOVERED = "recovered"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ImportRecoveryItem:
    operation_id: str
    status: ImportRecoveryStatus
    message: str

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, str) or not self.operation_id:
            raise ValueError("operation_id must be non-empty text")
        if not isinstance(self.status, ImportRecoveryStatus):
            raise TypeError("status must be ImportRecoveryStatus")
        if not isinstance(self.message, str) or not self.message.strip():
            raise ValueError("message must be non-empty text")


@dataclass(frozen=True, slots=True)
class ImportRecoveryResult:
    items: tuple[ImportRecoveryItem, ...]

    def __post_init__(self) -> None:
        if type(self.items) is not tuple or any(
            not isinstance(item, ImportRecoveryItem) for item in self.items
        ):
            raise TypeError("items must be a tuple of ImportRecoveryItem")

    @property
    def recovered_count(self) -> int:
        return sum(
            item.status is ImportRecoveryStatus.RECOVERED
            for item in self.items
        )

    @property
    def failed_count(self) -> int:
        return sum(
            item.status is ImportRecoveryStatus.FAILED for item in self.items
        )
