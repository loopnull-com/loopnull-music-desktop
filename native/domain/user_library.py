from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import UUID

from .audio import AudioMetadata
from .media_identity import TrackRef


class UserSongStorageMode(str, Enum):
    """Ownership semantics for a persisted user-song audio location."""

    REFERENCE = "reference"
    MANAGED = "managed"


class UserSongAvailability(str, Enum):
    """Persisted observation of whether a user-song file is available."""

    AVAILABLE = "available"
    MISSING_FILE = "missing_file"


class ImportOperationState(str, Enum):
    """Durable checkpoints for one filesystem/database import operation."""

    PREPARING = "PREPARING"
    STAGED = "STAGED"
    FILES_COMMITTED = "FILES_COMMITTED"


def normalize_public_id(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("public_id must be a string")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ValueError("public_id must be a standard UUID string") from exc
    normalized = str(parsed)
    if value != normalized:
        raise ValueError("public_id must be a canonical lowercase UUID string")
    return normalized


def normalize_operation_id(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("operation_id must be a string")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ValueError("operation_id must be a standard UUID string") from exc
    normalized = str(parsed)
    if value != normalized:
        raise ValueError(
            "operation_id must be a canonical lowercase UUID string"
        )
    return normalized


def normalize_reference_path(value: Path, *, field: str) -> Path:
    if not isinstance(value, Path):
        raise TypeError(f"{field} must be a Path")
    if not value.is_absolute():
        raise ValueError(f"{field} must be absolute")
    try:
        normalized = value.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"{field} could not be normalized") from exc
    if not normalized.is_absolute():
        raise ValueError(f"{field} must remain absolute after normalization")
    return normalized


def normalize_managed_relative_path(
    value: Path | PurePosixPath,
) -> PurePosixPath:
    if not isinstance(value, (Path, PurePosixPath)):
        raise TypeError("managed_relative_path must be a Path")
    raw = str(value)
    if not raw or raw != raw.strip():
        raise ValueError("managed_relative_path must be non-empty and trimmed")
    slash_normalized = raw.replace("\\", "/")
    if slash_normalized.endswith("/"):
        raise ValueError("managed_relative_path must identify a file path")
    raw_parts = slash_normalized.split("/")
    if any(part in {".", ".."} for part in raw_parts):
        raise ValueError("managed_relative_path must not contain . or ..")

    windows_path = PureWindowsPath(raw)
    if (
        windows_path.drive
        or windows_path.root
        or raw.startswith(("/", "\\"))
        or raw.startswith(("//", "\\\\"))
    ):
        raise ValueError(
            "managed_relative_path must not be absolute, drive-rooted, or UNC"
        )
    parts = tuple(part for part in windows_path.parts if part)
    if not parts:
        raise ValueError("managed_relative_path must contain a file name")
    normalized = PurePosixPath(*parts)
    if normalized.is_absolute() or ".." in normalized.parts:
        raise ValueError("managed_relative_path is unsafe")
    return normalized


def normalize_sha256(value: str, *, field: str = "sha256") -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    if (
        len(value) != 64
        or value != value.casefold()
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise ValueError(f"{field} must be 64 lowercase hexadecimal characters")
    return value


def _normalize_operation_path(
    value: Path | PurePosixPath | None,
    *,
    field: str,
    expected_root: str,
) -> PurePosixPath | None:
    if value is None:
        return None
    normalized = normalize_managed_relative_path(value)
    if not normalized.parts or normalized.parts[0] != expected_root:
        raise ValueError(f"{field} must be below {expected_root}/")
    return normalized


def canonical_reference_location_key(reference_path: Path) -> str:
    normalized = normalize_reference_path(
        reference_path,
        field="reference_path",
    )
    return f"reference:{normalized.as_posix().casefold()}"


def canonical_managed_location_key(
    managed_relative_path: Path | PurePosixPath,
) -> str:
    normalized = normalize_managed_relative_path(managed_relative_path)
    return f"managed:{normalized.as_posix().casefold()}"


def persistent_audio_metadata(metadata: AudioMetadata) -> AudioMetadata:
    if not isinstance(metadata, AudioMetadata):
        raise TypeError("metadata must be AudioMetadata")
    if metadata.duration_ms <= 0:
        raise ValueError("persisted metadata duration_ms must be positive")
    return AudioMetadata(
        title=metadata.title,
        artists=metadata.artists,
        album=metadata.album,
        duration_ms=metadata.duration_ms,
        bitrate_bps=metadata.bitrate_bps,
        sample_rate_hz=metadata.sample_rate_hz,
        channels=metadata.channels,
        embedded_artwork=None,
    )


def normalize_utc_datetime(value: datetime, *, field: str) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _validate_location(
    *,
    storage_mode: UserSongStorageMode,
    reference_path: Path | None,
    managed_relative_path: Path | PurePosixPath | None,
    original_path: Path | None,
) -> tuple[Path | None, PurePosixPath | None, Path | None]:
    if not isinstance(storage_mode, UserSongStorageMode):
        raise TypeError("storage_mode must be UserSongStorageMode")
    normalized_original = (
        None
        if original_path is None
        else normalize_reference_path(original_path, field="original_path")
    )
    if storage_mode is UserSongStorageMode.REFERENCE:
        if reference_path is None or managed_relative_path is not None:
            raise ValueError(
                "REFERENCE requires reference_path and forbids "
                "managed_relative_path"
            )
        return (
            normalize_reference_path(reference_path, field="reference_path"),
            None,
            normalized_original,
        )
    if reference_path is not None or managed_relative_path is None:
        raise ValueError(
            "MANAGED requires managed_relative_path and forbids reference_path"
        )
    return (
        None,
        normalize_managed_relative_path(managed_relative_path),
        normalized_original,
    )


def canonical_location_key_for(
    storage_mode: UserSongStorageMode,
    *,
    reference_path: Path | None,
    managed_relative_path: Path | PurePosixPath | None,
) -> str:
    if storage_mode is UserSongStorageMode.REFERENCE:
        if reference_path is None:
            raise ValueError("REFERENCE requires reference_path")
        return canonical_reference_location_key(reference_path)
    if storage_mode is UserSongStorageMode.MANAGED:
        if managed_relative_path is None:
            raise ValueError("MANAGED requires managed_relative_path")
        return canonical_managed_location_key(managed_relative_path)
    raise TypeError("storage_mode must be UserSongStorageMode")


@dataclass(frozen=True, slots=True)
class FileFingerprint:
    algorithm: str
    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.algorithm, str):
            raise TypeError("fingerprint algorithm must be a string")
        if not isinstance(self.value, str):
            raise TypeError("fingerprint value must be a string")
        algorithm = self.algorithm.strip().casefold()
        value = self.value.strip()
        if not algorithm or not value:
            raise ValueError("fingerprint algorithm and value must be non-empty")
        object.__setattr__(self, "algorithm", algorithm)
        object.__setattr__(self, "value", value)


@dataclass(frozen=True, slots=True)
class UserSongLocation:
    storage_mode: UserSongStorageMode
    reference_path: Path | None = None
    managed_relative_path: PurePosixPath | None = None
    original_path: Path | None = None

    def __post_init__(self) -> None:
        reference, managed, original = _validate_location(
            storage_mode=self.storage_mode,
            reference_path=self.reference_path,
            managed_relative_path=self.managed_relative_path,
            original_path=self.original_path,
        )
        object.__setattr__(self, "reference_path", reference)
        object.__setattr__(self, "managed_relative_path", managed)
        object.__setattr__(self, "original_path", original)

    @property
    def canonical_location_key(self) -> str:
        return canonical_location_key_for(
            self.storage_mode,
            reference_path=self.reference_path,
            managed_relative_path=self.managed_relative_path,
        )


@dataclass(frozen=True, slots=True)
class UserSongDraft:
    storage_mode: UserSongStorageMode
    metadata: AudioMetadata
    availability: UserSongAvailability
    file_size: int
    file_mtime_ns: int
    reference_path: Path | None = None
    managed_relative_path: PurePosixPath | None = None
    original_path: Path | None = None
    fingerprint: FileFingerprint | None = None
    public_id: str | None = None

    def __post_init__(self) -> None:
        reference, managed, original = _validate_location(
            storage_mode=self.storage_mode,
            reference_path=self.reference_path,
            managed_relative_path=self.managed_relative_path,
            original_path=self.original_path,
        )
        if not isinstance(self.metadata, AudioMetadata):
            raise TypeError("metadata must be AudioMetadata")
        persistent_audio_metadata(self.metadata)
        if not isinstance(self.availability, UserSongAvailability):
            raise TypeError("availability must be UserSongAvailability")
        for field in ("file_size", "file_mtime_ns"):
            value = getattr(self, field)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field} must be a non-negative integer")
        if self.fingerprint is not None and not isinstance(
            self.fingerprint,
            FileFingerprint,
        ):
            raise TypeError("fingerprint must be FileFingerprint or None")
        if self.public_id is not None:
            normalize_public_id(self.public_id)
        object.__setattr__(self, "reference_path", reference)
        object.__setattr__(self, "managed_relative_path", managed)
        object.__setattr__(self, "original_path", original)

    @property
    def location(self) -> UserSongLocation:
        return UserSongLocation(
            storage_mode=self.storage_mode,
            reference_path=self.reference_path,
            managed_relative_path=self.managed_relative_path,
            original_path=self.original_path,
        )


@dataclass(frozen=True, slots=True)
class UserSong:
    database_id: int
    public_id: str
    storage_mode: UserSongStorageMode
    reference_path: Path | None
    managed_relative_path: PurePosixPath | None
    original_path: Path | None
    canonical_location_key: str
    metadata: AudioMetadata
    availability: UserSongAvailability
    file_size: int
    file_mtime_ns: int
    fingerprint: FileFingerprint | None
    imported_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        if type(self.database_id) is not int or self.database_id <= 0:
            raise ValueError("database_id must be a positive integer")
        normalize_public_id(self.public_id)
        reference, managed, original = _validate_location(
            storage_mode=self.storage_mode,
            reference_path=self.reference_path,
            managed_relative_path=self.managed_relative_path,
            original_path=self.original_path,
        )
        expected_key = canonical_location_key_for(
            self.storage_mode,
            reference_path=reference,
            managed_relative_path=managed,
        )
        if self.canonical_location_key != expected_key:
            raise ValueError("canonical_location_key does not match the location")
        persistent_metadata = persistent_audio_metadata(self.metadata)
        if self.metadata.embedded_artwork is not None:
            raise ValueError("persisted UserSong metadata cannot contain artwork")
        if not isinstance(self.availability, UserSongAvailability):
            raise TypeError("availability must be UserSongAvailability")
        for field in ("file_size", "file_mtime_ns"):
            value = getattr(self, field)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field} must be a non-negative integer")
        if self.fingerprint is not None and not isinstance(
            self.fingerprint,
            FileFingerprint,
        ):
            raise TypeError("fingerprint must be FileFingerprint or None")
        imported = normalize_utc_datetime(
            self.imported_at,
            field="imported_at",
        )
        updated = normalize_utc_datetime(self.updated_at, field="updated_at")
        if updated < imported:
            raise ValueError("updated_at must not precede imported_at")
        object.__setattr__(self, "reference_path", reference)
        object.__setattr__(self, "managed_relative_path", managed)
        object.__setattr__(self, "original_path", original)
        object.__setattr__(self, "metadata", persistent_metadata)
        object.__setattr__(self, "imported_at", imported)
        object.__setattr__(self, "updated_at", updated)

    @property
    def location(self) -> UserSongLocation:
        return UserSongLocation(
            storage_mode=self.storage_mode,
            reference_path=self.reference_path,
            managed_relative_path=self.managed_relative_path,
            original_path=self.original_path,
        )


@dataclass(frozen=True, slots=True)
class UserSongListItem:
    """Filesystem-resolved, Qt-independent row for the permanent user library."""

    song: UserSong
    track_ref: TrackRef
    resolved_audio_path: Path | None
    resolved_artwork_path: Path | None
    audio_missing: bool
    artwork_missing: bool

    def __post_init__(self) -> None:
        if not isinstance(self.song, UserSong):
            raise TypeError("song must be UserSong")
        if not isinstance(self.track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef")
        if self.track_ref != TrackRef.user(self.song.public_id):
            raise ValueError("track_ref must identify the supplied user song")
        for field in ("resolved_audio_path", "resolved_artwork_path"):
            value = getattr(self, field)
            if value is not None and (
                not isinstance(value, Path) or not value.is_absolute()
            ):
                raise ValueError(f"{field} must be an absolute Path or None")
        if type(self.audio_missing) is not bool:
            raise TypeError("audio_missing must be bool")
        if type(self.artwork_missing) is not bool:
            raise TypeError("artwork_missing must be bool")
        if not self.audio_missing and self.resolved_audio_path is None:
            raise ValueError(
                "an available audio row requires resolved_audio_path"
            )


@dataclass(frozen=True, slots=True)
class UserSongArtworkDraft:
    relative_path: PurePosixPath
    mime_type: str
    byte_size: int
    sha256: str

    def __post_init__(self) -> None:
        relative_path = _normalize_operation_path(
            self.relative_path,
            field="relative_path",
            expected_root="artwork",
        )
        assert relative_path is not None
        if self.mime_type not in {"image/jpeg", "image/png"}:
            raise ValueError("mime_type must be image/jpeg or image/png")
        expected_suffix = (
            ".jpg" if self.mime_type == "image/jpeg" else ".png"
        )
        if relative_path.suffix.casefold() != expected_suffix:
            raise ValueError("artwork suffix does not match mime_type")
        if type(self.byte_size) is not int or self.byte_size <= 0:
            raise ValueError("byte_size must be a positive integer")
        normalize_sha256(self.sha256)
        object.__setattr__(self, "relative_path", relative_path)


@dataclass(frozen=True, slots=True)
class UserSongArtwork:
    database_id: int
    user_song_database_id: int
    public_id: str
    relative_path: PurePosixPath
    mime_type: str
    byte_size: int
    sha256: str
    created_at: datetime

    def __post_init__(self) -> None:
        if type(self.database_id) is not int or self.database_id <= 0:
            raise ValueError("database_id must be a positive integer")
        if (
            type(self.user_song_database_id) is not int
            or self.user_song_database_id <= 0
        ):
            raise ValueError(
                "user_song_database_id must be a positive integer"
            )
        normalize_public_id(self.public_id)
        draft = UserSongArtworkDraft(
            relative_path=self.relative_path,
            mime_type=self.mime_type,
            byte_size=self.byte_size,
            sha256=self.sha256,
        )
        created_at = normalize_utc_datetime(
            self.created_at,
            field="created_at",
        )
        object.__setattr__(self, "relative_path", draft.relative_path)
        object.__setattr__(self, "created_at", created_at)


@dataclass(frozen=True, slots=True)
class ImportOperationDraft:
    operation_id: str
    public_id: str
    storage_mode: UserSongStorageMode
    staging_audio_relative_path: PurePosixPath | None
    staging_artwork_relative_path: PurePosixPath | None
    final_audio_relative_path: PurePosixPath | None
    final_artwork_relative_path: PurePosixPath | None
    state: ImportOperationState = ImportOperationState.PREPARING

    def __post_init__(self) -> None:
        normalize_operation_id(self.operation_id)
        normalize_public_id(self.public_id)
        if not isinstance(self.storage_mode, UserSongStorageMode):
            raise TypeError("storage_mode must be UserSongStorageMode")
        if not isinstance(self.state, ImportOperationState):
            raise TypeError("state must be ImportOperationState")
        staging_audio = _normalize_operation_path(
            self.staging_audio_relative_path,
            field="staging_audio_relative_path",
            expected_root=".staging",
        )
        staging_artwork = _normalize_operation_path(
            self.staging_artwork_relative_path,
            field="staging_artwork_relative_path",
            expected_root=".staging",
        )
        final_audio = _normalize_operation_path(
            self.final_audio_relative_path,
            field="final_audio_relative_path",
            expected_root="audio",
        )
        final_artwork = _normalize_operation_path(
            self.final_artwork_relative_path,
            field="final_artwork_relative_path",
            expected_root="artwork",
        )
        if self.storage_mode is UserSongStorageMode.REFERENCE:
            if staging_audio is not None or final_audio is not None:
                raise ValueError(
                    "REFERENCE import operations cannot own audio paths"
                )
        elif staging_audio is None or final_audio is None:
            raise ValueError(
                "MANAGED import operations require staging/final audio paths"
            )
        if (staging_artwork is None) != (final_artwork is None):
            raise ValueError(
                "staging and final artwork paths must both be set or NULL"
            )
        object.__setattr__(
            self,
            "staging_audio_relative_path",
            staging_audio,
        )
        object.__setattr__(
            self,
            "staging_artwork_relative_path",
            staging_artwork,
        )
        object.__setattr__(self, "final_audio_relative_path", final_audio)
        object.__setattr__(
            self,
            "final_artwork_relative_path",
            final_artwork,
        )


@dataclass(frozen=True, slots=True)
class ImportOperation:
    operation_id: str
    public_id: str
    storage_mode: UserSongStorageMode
    state: ImportOperationState
    staging_audio_relative_path: PurePosixPath | None
    staging_artwork_relative_path: PurePosixPath | None
    final_audio_relative_path: PurePosixPath | None
    final_artwork_relative_path: PurePosixPath | None
    created_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        draft = ImportOperationDraft(
            operation_id=self.operation_id,
            public_id=self.public_id,
            storage_mode=self.storage_mode,
            state=self.state,
            staging_audio_relative_path=self.staging_audio_relative_path,
            staging_artwork_relative_path=self.staging_artwork_relative_path,
            final_audio_relative_path=self.final_audio_relative_path,
            final_artwork_relative_path=self.final_artwork_relative_path,
        )
        created_at = normalize_utc_datetime(
            self.created_at,
            field="created_at",
        )
        updated_at = normalize_utc_datetime(
            self.updated_at,
            field="updated_at",
        )
        if updated_at < created_at:
            raise ValueError("updated_at must not precede created_at")
        object.__setattr__(
            self,
            "staging_audio_relative_path",
            draft.staging_audio_relative_path,
        )
        object.__setattr__(
            self,
            "staging_artwork_relative_path",
            draft.staging_artwork_relative_path,
        )
        object.__setattr__(
            self,
            "final_audio_relative_path",
            draft.final_audio_relative_path,
        )
        object.__setattr__(
            self,
            "final_artwork_relative_path",
            draft.final_artwork_relative_path,
        )
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "updated_at", updated_at)
