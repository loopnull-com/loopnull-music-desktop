from __future__ import annotations

import hashlib
import logging
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from native.core.errors import (
    UserLibraryError,
    UserSongAssetCompensationError,
    UserSongAssetError,
    UserSongConflictError,
    UserSongDataError,
    UserSongPathError,
)
from native.core.paths import PathLayout
from native.domain.audio import (
    AudioInspectionFailureReason,
    AudioMetadata,
    EmbeddedArtwork,
)
from native.domain.song import SongAvailability, TemporarySong
from native.domain.user_import import (
    ImportBatchResult,
    ImportFailureReason,
    ImportItemResult,
    ImportItemStatus,
    ImportPhase,
    ImportProgress,
    ImportRecoveryItem,
    ImportRecoveryResult,
    ImportRecoveryStatus,
    UserImportRequest,
)
from native.domain.user_library import (
    FileFingerprint,
    ImportOperation,
    ImportOperationDraft,
    ImportOperationState,
    UserSong,
    UserSongArtworkDraft,
    UserSongAvailability,
    UserSongDraft,
    UserSongStorageMode,
    canonical_reference_location_key,
    normalize_public_id,
)
from native.repositories.user_library import UserLibraryRepository

from .file_fingerprint import (
    FILE_STREAM_CHUNK_SIZE,
    FileFingerprintReadError,
    FileTransferCancelled,
    ManagedCopyError,
    copy_file_with_sha256,
    hash_file_sha256,
)
from .mp3_metadata import AudioMetadataReader

ProgressCallback = Callable[[ImportProgress], None]
ItemResultCallback = Callable[[int, ImportItemResult], None]
CancellationCallback = Callable[[], bool]
Clock = Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class _FileSnapshot:
    file_size: int
    file_mtime_ns: int

    @classmethod
    def from_stat(cls, status: os.stat_result) -> _FileSnapshot:
        return cls(
            file_size=status.st_size,
            file_mtime_ns=status.st_mtime_ns,
        )


class _ItemFailure(Exception):
    def __init__(self, reason: ImportFailureReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.public_message = message


class UserImportService:
    """Synchronous, Qt-independent permanent user-song import core."""

    def __init__(
        self,
        layout: PathLayout,
        repository: UserLibraryRepository,
        metadata_reader: AudioMetadataReader,
        *,
        logger: logging.Logger | None = None,
        clock: Clock | None = None,
    ) -> None:
        if not isinstance(layout, PathLayout):
            raise TypeError("layout must be PathLayout")
        if not isinstance(repository, UserLibraryRepository):
            raise TypeError("repository must be UserLibraryRepository")
        if not isinstance(metadata_reader, AudioMetadataReader):
            raise TypeError("metadata_reader must implement AudioMetadataReader")
        if clock is not None and not callable(clock):
            raise TypeError("clock must be callable or None")
        if (
            repository.database_path
            != layout.user_library_database_file
            or repository.managed_import_root
            != layout.managed_import_root.resolve(strict=False)
        ):
            raise ValueError("repository and layout must describe the same roots")
        self._layout = layout
        self._repository = repository
        self._metadata_reader = metadata_reader
        self._logger = logger or logging.getLogger(__name__)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._initialized = False
        self._recovery_completed = False
        self._last_recovery_result: ImportRecoveryResult | None = None

    @property
    def repository(self) -> UserLibraryRepository:
        return self._repository

    @property
    def last_recovery_result(self) -> ImportRecoveryResult | None:
        return self._last_recovery_result

    def prepare(self) -> None:
        self._ensure_initialized()
        if not self._recovery_completed:
            self._last_recovery_result = self._recover_initialized()
            self._recovery_completed = True

    def import_songs(
        self,
        request: UserImportRequest,
        *,
        progress_callback: ProgressCallback | None = None,
        item_result_callback: ItemResultCallback | None = None,
        is_cancelled: CancellationCallback | None = None,
    ) -> ImportBatchResult:
        if not isinstance(request, UserImportRequest):
            raise TypeError("request must be UserImportRequest")
        if progress_callback is not None and not callable(progress_callback):
            raise TypeError("progress_callback must be callable or None")
        if item_result_callback is not None and not callable(
            item_result_callback
        ):
            raise TypeError("item_result_callback must be callable or None")
        if is_cancelled is not None and not callable(is_cancelled):
            raise TypeError("is_cancelled must be callable or None")

        try:
            self.prepare()
        except Exception:
            self._logger.exception("User import preparation failed")
            failed_items = tuple(
                self._failed_result(
                    song,
                    ImportFailureReason.DATABASE_FAILED,
                    "The user library could not be prepared.",
                )
                for song in request.songs
            )
            for index, item in enumerate(failed_items):
                self._emit_item_result(item_result_callback, index, item)
            result = ImportBatchResult(items=failed_items)
            self._log_batch(result)
            return result

        results: list[ImportItemResult] = []
        first_result_by_identity: dict[str, ImportItemResult] = {}
        total_items = len(request.songs)
        for index, song in enumerate(request.songs):
            if self._cancel_requested(is_cancelled):
                for remaining_index, remaining in enumerate(
                    request.songs[index:],
                    start=index,
                ):
                    cancelled = self._cancelled_result(remaining)
                    results.append(cancelled)
                    self._emit_item_result(
                        item_result_callback,
                        remaining_index,
                        cancelled,
                    )
                    self._emit_progress(
                        progress_callback,
                        total_items=total_items,
                        completed_items=remaining_index + 1,
                        current_index=remaining_index,
                        current_name=remaining.file_path.name,
                        phase=ImportPhase.COMPLETED,
                        current_bytes=0,
                        current_total_bytes=0,
                    )
                break

            first = first_result_by_identity.get(song.identity)
            if first is not None:
                existing_ids = (
                    (first.public_id,)
                    if first.public_id is not None
                    else first.existing_public_ids
                )
                item = ImportItemResult(
                    temporary_identity=song.identity,
                    source_path=song.file_path,
                    status=ImportItemStatus.DUPLICATE_LOCATION,
                    existing_public_ids=existing_ids,
                    message=(
                        "This temporary-song location already appeared in "
                        "the current import request."
                    ),
                )
            else:
                item = self._import_one(
                    song,
                    request.storage_mode,
                    index=index,
                    total_items=total_items,
                    completed_items=len(results),
                    progress_callback=progress_callback,
                    is_cancelled=is_cancelled,
                )
                first_result_by_identity[song.identity] = item
            results.append(item)
            self._emit_item_result(item_result_callback, index, item)
            self._emit_progress(
                progress_callback,
                total_items=total_items,
                completed_items=len(results),
                current_index=index,
                current_name=song.file_path.name,
                phase=ImportPhase.COMPLETED,
                current_bytes=0,
                current_total_bytes=0,
            )
            if item.status is ImportItemStatus.CANCELLED:
                for remaining_index, remaining in enumerate(
                    request.songs[index + 1 :],
                    start=index + 1,
                ):
                    cancelled = self._cancelled_result(remaining)
                    results.append(cancelled)
                    self._emit_item_result(
                        item_result_callback,
                        remaining_index,
                        cancelled,
                    )
                    self._emit_progress(
                        progress_callback,
                        total_items=total_items,
                        completed_items=len(results),
                        current_index=remaining_index,
                        current_name=remaining.file_path.name,
                        phase=ImportPhase.COMPLETED,
                        current_bytes=0,
                        current_total_bytes=0,
                    )
                break

        result = ImportBatchResult(
            items=tuple(results),
            was_cancelled=any(
                item.status is ImportItemStatus.CANCELLED for item in results
            ),
        )
        self._log_batch(result)
        return result

    def recover_incomplete_imports(self) -> ImportRecoveryResult:
        self._ensure_initialized()
        result = self._recover_initialized()
        self._last_recovery_result = result
        self._recovery_completed = True
        return result

    def relocate_reference_song(
        self,
        public_id: str,
        new_path: Path,
    ) -> UserSong:
        self.prepare()
        normalized_id = normalize_public_id(public_id)
        current = self._repository.get_song(normalized_id)
        if current is None:
            raise UserSongDataError("The referenced user song does not exist.")
        if current.storage_mode is not UserSongStorageMode.REFERENCE:
            raise UserSongDataError("Managed user songs cannot be relocated.")
        try:
            source, snapshot, metadata = self._inspect_current_file(new_path)
        except _ItemFailure as exc:
            raise UserSongPathError(exc.public_message) from exc
        try:
            fingerprint = hash_file_sha256(
                source,
                expected_size=snapshot.file_size,
            )
        except (FileFingerprintReadError, FileTransferCancelled) as exc:
            raise UserSongDataError(
                "The relocation file could not be fingerprinted."
            ) from exc
        try:
            changed = self._snapshot(source) != snapshot
        except _ItemFailure as exc:
            raise UserSongPathError(exc.public_message) from exc
        if changed:
            raise UserSongDataError(
                "The relocation file changed while it was being verified."
            )
        if (
            current.fingerprint is not None
            and current.fingerprint != fingerprint
        ):
            raise UserSongConflictError(
                "The relocation file does not match the stored fingerprint."
            )
        relocated = self._repository.relocate_reference_song(
            normalized_id,
            reference_path=source,
            metadata=metadata,
            fingerprint=fingerprint,
            file_size=snapshot.file_size,
            file_mtime_ns=snapshot.file_mtime_ns,
        )
        if relocated is None:
            raise UserSongDataError("The referenced user song no longer exists.")
        return relocated

    def remove_user_song(
        self,
        public_id: str,
        *,
        delete_managed_audio: bool = True,
        delete_artwork: bool = True,
    ) -> bool:
        if type(delete_managed_audio) is not bool:
            raise TypeError("delete_managed_audio must be bool")
        if type(delete_artwork) is not bool:
            raise TypeError("delete_artwork must be bool")
        self.prepare()
        normalized_id = normalize_public_id(public_id)
        song = self._repository.get_song(normalized_id)
        if song is None:
            return False
        artwork = self._repository.get_artwork(normalized_id)

        originals: list[Path] = []
        if (
            song.storage_mode is UserSongStorageMode.MANAGED
            and delete_managed_audio
        ):
            if song.managed_relative_path is None:
                raise UserSongPathError(
                    "The managed song has no managed audio path."
                )
            originals.append(
                self._repository.resolve_managed_asset_path(
                    song.managed_relative_path
                )
            )
        if artwork is not None and delete_artwork:
            originals.append(
                self._repository.resolve_managed_asset_path(
                    artwork.relative_path
                )
            )

        delete_root = (
            self._layout.managed_staging_root / f"delete-{uuid4()}"
        ).resolve(strict=False)
        if not delete_root.is_relative_to(
            self._layout.managed_staging_root.resolve(strict=False)
        ):
            raise UserSongPathError("The delete staging path is unsafe.")
        moved: list[tuple[Path, Path]] = []
        try:
            if originals:
                delete_root.mkdir(parents=True, exist_ok=False)
            for index, original in enumerate(originals):
                if not original.exists():
                    continue
                if not original.is_file():
                    raise UserSongAssetError(
                        "A managed user-song asset is not a regular file."
                    )
                staged = delete_root / f"{index}-{original.name}"
                original.rename(staged)
                moved.append((original, staged))
        except Exception as exc:
            self._restore_removed_assets(moved)
            self._remove_empty_directory(delete_root)
            if isinstance(exc, UserLibraryError):
                raise
            raise UserSongAssetError(
                "Managed user-song assets could not be staged for removal."
            ) from exc

        try:
            deleted = self._repository.delete_song(normalized_id)
        except Exception:
            self._restore_removed_assets(moved)
            self._remove_empty_directory(delete_root)
            raise
        if not deleted:
            self._restore_removed_assets(moved)
            self._remove_empty_directory(delete_root)
            return False

        cleanup_errors: list[OSError] = []
        for unused_original, staged in moved:
            try:
                staged.unlink(missing_ok=True)
            except OSError as exc:
                cleanup_errors.append(exc)
                self._logger.exception(
                    "A staged user-song deletion could not be finalized"
                )
        self._remove_empty_directory(delete_root)
        if cleanup_errors:
            raise UserSongAssetError(
                "The song record was removed, but staged asset cleanup failed."
            )
        return True

    def _import_one(
        self,
        song: TemporarySong,
        storage_mode: UserSongStorageMode,
        *,
        index: int,
        total_items: int,
        completed_items: int,
        progress_callback: ProgressCallback | None,
        is_cancelled: CancellationCallback | None,
    ) -> ImportItemResult:
        operation: ImportOperation | None = None
        owned_paths: set[Path] = set()
        source = song.file_path
        snapshot: _FileSnapshot | None = None
        try:
            self._emit_progress(
                progress_callback,
                total_items=total_items,
                completed_items=completed_items,
                current_index=index,
                current_name=source.name,
                phase=ImportPhase.VALIDATING,
                current_bytes=0,
                current_total_bytes=0,
            )
            if (
                song.metadata is None
                or song.availability is not SongAvailability.AVAILABLE
            ):
                raise _ItemFailure(
                    ImportFailureReason.INVALID_TEMPORARY_SONG,
                    "The temporary song is not valid for permanent import.",
                )
            source, snapshot, metadata = self._inspect_current_file(source)

            if storage_mode is UserSongStorageMode.REFERENCE:
                existing_location = self._repository.find_by_location_key(
                    canonical_reference_location_key(source)
                )
                if existing_location:
                    return ImportItemResult(
                        temporary_identity=song.identity,
                        source_path=source,
                        status=ImportItemStatus.DUPLICATE_LOCATION,
                        existing_public_ids=tuple(
                            item.public_id for item in existing_location
                        ),
                        message="This referenced file location already exists.",
                    )

            public_id = str(uuid4())
            operation_id = str(uuid4())
            artwork = metadata.embedded_artwork
            extension = self._artwork_extension(artwork)
            staging_audio_relative = (
                None
                if storage_mode is UserSongStorageMode.REFERENCE
                else PurePosixPath(
                    ".staging",
                    f"{operation_id}.audio.tmp",
                )
            )
            final_audio_relative = (
                None
                if storage_mode is UserSongStorageMode.REFERENCE
                else PurePosixPath("audio", f"{public_id}.mp3")
            )
            staging_artwork_relative = (
                None
                if artwork is None
                else PurePosixPath(
                    ".staging",
                    f"{operation_id}.artwork.tmp",
                )
            )
            final_artwork_relative = (
                None
                if extension is None
                else PurePosixPath("artwork", f"{public_id}{extension}")
            )
            operation_draft = ImportOperationDraft(
                operation_id=operation_id,
                public_id=public_id,
                storage_mode=storage_mode,
                staging_audio_relative_path=staging_audio_relative,
                staging_artwork_relative_path=staging_artwork_relative,
                final_audio_relative_path=final_audio_relative,
                final_artwork_relative_path=final_artwork_relative,
            )
            candidate_paths = tuple(
                self._repository.resolve_managed_asset_path(path)
                for path in (
                    staging_audio_relative,
                    staging_artwork_relative,
                    final_audio_relative,
                    final_artwork_relative,
                )
                if path is not None
            )
            if any(path.exists() for path in candidate_paths):
                raise _ItemFailure(
                    ImportFailureReason.PATH_CONFLICT,
                    "An import asset path already exists.",
                )
            operation = self._repository.create_import_operation(
                operation_draft
            )
            self._logger.debug(
                "Import operation started file=%s operation_id=%s public_id=%s",
                source.name,
                operation_id,
                public_id,
            )

            if storage_mode is UserSongStorageMode.REFERENCE:
                self._emit_progress(
                    progress_callback,
                    total_items=total_items,
                    completed_items=completed_items,
                    current_index=index,
                    current_name=source.name,
                    phase=ImportPhase.HASHING,
                    current_bytes=0,
                    current_total_bytes=snapshot.file_size,
                )
                fingerprint = hash_file_sha256(
                    source,
                    expected_size=snapshot.file_size,
                    progress_callback=lambda current, total: (
                        self._emit_progress(
                            progress_callback,
                            total_items=total_items,
                            completed_items=completed_items,
                            current_index=index,
                            current_name=source.name,
                            phase=ImportPhase.HASHING,
                            current_bytes=current,
                            current_total_bytes=total,
                        )
                    ),
                    is_cancelled=is_cancelled,
                )
            else:
                assert staging_audio_relative is not None
                staging_audio = (
                    self._repository.resolve_managed_asset_path(
                        staging_audio_relative
                    )
                )
                owned_paths.add(staging_audio)
                self._emit_progress(
                    progress_callback,
                    total_items=total_items,
                    completed_items=completed_items,
                    current_index=index,
                    current_name=source.name,
                    phase=ImportPhase.COPYING,
                    current_bytes=0,
                    current_total_bytes=snapshot.file_size,
                )
                copy_result = copy_file_with_sha256(
                    source,
                    staging_audio,
                    expected_size=snapshot.file_size,
                    progress_callback=lambda current, total: (
                        self._emit_progress(
                            progress_callback,
                            total_items=total_items,
                            completed_items=completed_items,
                            current_index=index,
                            current_name=source.name,
                            phase=ImportPhase.COPYING,
                            current_bytes=current,
                            current_total_bytes=total,
                        )
                    ),
                    is_cancelled=is_cancelled,
                )
                fingerprint = copy_result.fingerprint

            if self._snapshot(source) != snapshot:
                raise _ItemFailure(
                    ImportFailureReason.SOURCE_CHANGED,
                    "The source file changed during import.",
                )
            if self._cancel_requested(is_cancelled):
                raise FileTransferCancelled

            duplicates = self._repository.find_by_fingerprint(fingerprint)
            if duplicates:
                self._cleanup_failed_operation(operation, owned_paths)
                operation = None
                return ImportItemResult(
                    temporary_identity=song.identity,
                    source_path=source,
                    status=ImportItemStatus.DUPLICATE_FINGERPRINT,
                    existing_public_ids=tuple(
                        item.public_id for item in duplicates
                    ),
                    message="An identical SHA-256 file already exists.",
                )

            artwork_draft: UserSongArtworkDraft | None = None
            if artwork is not None:
                assert staging_artwork_relative is not None
                assert final_artwork_relative is not None
                staging_artwork = (
                    self._repository.resolve_managed_asset_path(
                        staging_artwork_relative
                    )
                )
                owned_paths.add(staging_artwork)
                self._emit_progress(
                    progress_callback,
                    total_items=total_items,
                    completed_items=completed_items,
                    current_index=index,
                    current_name=source.name,
                    phase=ImportPhase.WRITING_ARTWORK,
                    current_bytes=0,
                    current_total_bytes=len(artwork.data),
                )
                artwork_sha256 = self._write_artwork(
                    staging_artwork,
                    artwork,
                    is_cancelled=is_cancelled,
                    progress_callback=lambda current, total: (
                        self._emit_progress(
                            progress_callback,
                            total_items=total_items,
                            completed_items=completed_items,
                            current_index=index,
                            current_name=source.name,
                            phase=ImportPhase.WRITING_ARTWORK,
                            current_bytes=current,
                            current_total_bytes=total,
                        )
                    ),
                )
                artwork_draft = UserSongArtworkDraft(
                    relative_path=final_artwork_relative,
                    mime_type=artwork.mime_type,
                    byte_size=len(artwork.data),
                    sha256=artwork_sha256,
                )
            if self._cancel_requested(is_cancelled):
                raise FileTransferCancelled

            operation = self._repository.update_import_operation_state(
                operation.operation_id,
                ImportOperationState.STAGED,
            )
            self._emit_progress(
                progress_callback,
                total_items=total_items,
                completed_items=completed_items,
                current_index=index,
                current_name=source.name,
                phase=ImportPhase.COMMITTING,
                current_bytes=0,
                current_total_bytes=snapshot.file_size,
            )
            if staging_audio_relative is not None:
                assert final_audio_relative is not None
                self._commit_staged_asset(
                    staging_audio_relative,
                    final_audio_relative,
                    owned_paths,
                    failure_reason=ImportFailureReason.COPY_FAILED,
                )
            if staging_artwork_relative is not None:
                assert final_artwork_relative is not None
                self._commit_staged_asset(
                    staging_artwork_relative,
                    final_artwork_relative,
                    owned_paths,
                    failure_reason=ImportFailureReason.ARTWORK_WRITE_FAILED,
                )
            operation = self._repository.update_import_operation_state(
                operation.operation_id,
                ImportOperationState.FILES_COMMITTED,
            )

            draft = UserSongDraft(
                storage_mode=storage_mode,
                reference_path=(
                    source
                    if storage_mode is UserSongStorageMode.REFERENCE
                    else None
                ),
                managed_relative_path=final_audio_relative,
                original_path=(
                    source
                    if storage_mode is UserSongStorageMode.MANAGED
                    else None
                ),
                metadata=metadata,
                availability=UserSongAvailability.AVAILABLE,
                file_size=snapshot.file_size,
                file_mtime_ns=snapshot.file_mtime_ns,
                fingerprint=fingerprint,
                public_id=public_id,
            )
            imported = self._repository.commit_import(
                draft,
                artwork_draft,
                operation.operation_id,
            )
            operation = None
            owned_paths.clear()
            return ImportItemResult(
                temporary_identity=song.identity,
                source_path=source,
                status=ImportItemStatus.IMPORTED,
                public_id=imported.public_id,
                message="The user song was imported.",
            )
        except FileTransferCancelled:
            if operation is not None:
                self._cleanup_failed_operation(operation, owned_paths)
            return self._cancelled_result(song, source_path=source)
        except _ItemFailure as exc:
            if operation is not None:
                self._cleanup_failed_operation(operation, owned_paths)
            return self._failed_result(
                song,
                exc.reason,
                exc.public_message,
                source_path=source,
            )
        except FileFingerprintReadError:
            self._logger.exception(
                "Fingerprinting failed for file=%s",
                source.name,
            )
            if operation is not None:
                self._cleanup_failed_operation(operation, owned_paths)
            if snapshot is not None and self._source_changed(
                source,
                snapshot,
            ):
                return self._failed_result(
                    song,
                    ImportFailureReason.SOURCE_CHANGED,
                    "The source file changed during import.",
                    source_path=source,
                )
            return self._failed_result(
                song,
                ImportFailureReason.FINGERPRINT_FAILED,
                "The source file could not be fingerprinted.",
                source_path=source,
            )
        except ManagedCopyError:
            self._logger.exception(
                "Managed copy failed for file=%s",
                source.name,
            )
            if operation is not None:
                self._cleanup_failed_operation(operation, owned_paths)
            if snapshot is not None and self._source_changed(
                source,
                snapshot,
            ):
                return self._failed_result(
                    song,
                    ImportFailureReason.SOURCE_CHANGED,
                    "The source file changed during import.",
                    source_path=source,
                )
            return self._failed_result(
                song,
                ImportFailureReason.COPY_FAILED,
                "The source file could not be copied into managed storage.",
                source_path=source,
            )
        except UserLibraryError:
            self._logger.exception(
                "Database import stage failed for file=%s",
                source.name,
            )
            if operation is not None:
                self._cleanup_failed_operation(operation, owned_paths)
            return self._failed_result(
                song,
                ImportFailureReason.DATABASE_FAILED,
                "The user song could not be committed to the library.",
                source_path=source,
            )
        except Exception:
            self._logger.exception(
                "Unexpected user import failure for file=%s",
                source.name,
            )
            if operation is not None:
                self._cleanup_failed_operation(operation, owned_paths)
            return self._failed_result(
                song,
                ImportFailureReason.INTERNAL_ERROR,
                "The user song could not be imported.",
                source_path=source,
            )

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        for directory in (
            self._layout.managed_audio_root,
            self._layout.managed_artwork_root,
            self._layout.managed_staging_root,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        self._repository.initialize()
        prepared_at = self._utc_now()
        self._logger.debug(
            "User import service prepared at %s",
            prepared_at.isoformat(),
        )
        self._initialized = True

    def _recover_initialized(self) -> ImportRecoveryResult:
        items: list[ImportRecoveryItem] = []
        for operation_id in self._repository.list_import_operation_ids():
            try:
                operation = self._repository.get_import_operation(operation_id)
                if operation is None:
                    continue
                staging_paths, final_paths = self._resolved_operation_paths(
                    operation
                )
                song_exists = (
                    self._repository.get_song(operation.public_id) is not None
                )
                paths_to_remove = (
                    staging_paths
                    if song_exists
                    else staging_paths + final_paths
                )
                errors = self._unlink_paths(paths_to_remove)
                if errors:
                    raise UserSongAssetError(
                        "One or more incomplete import assets could not be removed."
                    )
                if not self._repository.delete_import_operation(operation_id):
                    raise UserSongDataError(
                        "The incomplete import operation no longer exists."
                    )
                items.append(
                    ImportRecoveryItem(
                        operation_id=operation_id,
                        status=ImportRecoveryStatus.RECOVERED,
                        message="The incomplete import operation was recovered.",
                    )
                )
            except Exception:
                self._logger.exception(
                    "Incomplete import recovery failed operation_id=%s",
                    operation_id,
                )
                items.append(
                    ImportRecoveryItem(
                        operation_id=operation_id,
                        status=ImportRecoveryStatus.FAILED,
                        message=(
                            "The incomplete import operation requires "
                            "manual diagnosis."
                        ),
                    )
                )
        return ImportRecoveryResult(items=tuple(items))

    def _resolved_operation_paths(
        self,
        operation: ImportOperation,
    ) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
        staging = (
            operation.staging_audio_relative_path,
            operation.staging_artwork_relative_path,
        )
        final = (
            operation.final_audio_relative_path,
            operation.final_artwork_relative_path,
        )
        return (
            tuple(
                self._repository.resolve_managed_asset_path(path)
                for path in staging
                if path is not None
            ),
            tuple(
                self._repository.resolve_managed_asset_path(path)
                for path in final
                if path is not None
            ),
        )

    def _inspect_current_file(
        self,
        file_path: Path,
    ) -> tuple[Path, _FileSnapshot, AudioMetadata]:
        if not isinstance(file_path, Path) or not file_path.is_absolute():
            raise _ItemFailure(
                ImportFailureReason.INVALID_TEMPORARY_SONG,
                "The source path is not a valid absolute MP3 path.",
            )
        try:
            source = file_path.resolve(strict=True)
            status_before = source.stat()
        except FileNotFoundError as exc:
            raise _ItemFailure(
                ImportFailureReason.SOURCE_NOT_FOUND,
                "The source file was not found.",
            ) from exc
        except PermissionError as exc:
            raise _ItemFailure(
                ImportFailureReason.SOURCE_UNREADABLE,
                "The source file could not be accessed.",
            ) from exc
        except OSError as exc:
            raise _ItemFailure(
                ImportFailureReason.SOURCE_UNREADABLE,
                "The source file could not be inspected.",
            ) from exc
        if not stat.S_ISREG(status_before.st_mode):
            raise _ItemFailure(
                ImportFailureReason.SOURCE_NOT_A_FILE,
                "The source path is not a regular file.",
            )
        if source.suffix.casefold() != ".mp3":
            raise _ItemFailure(
                ImportFailureReason.INVALID_TEMPORARY_SONG,
                "The source file is not an MP3.",
            )
        if not os.access(source, os.R_OK):
            raise _ItemFailure(
                ImportFailureReason.SOURCE_UNREADABLE,
                "The source file is not readable.",
            )

        before = _FileSnapshot.from_stat(status_before)
        inspection = self._metadata_reader.inspect(source)
        try:
            after_inspection = self._snapshot(source)
        except _ItemFailure:
            raise
        if after_inspection != before:
            raise _ItemFailure(
                ImportFailureReason.SOURCE_CHANGED,
                "The source file changed during metadata validation.",
            )
        if not inspection.succeeded or inspection.metadata is None:
            reason = {
                AudioInspectionFailureReason.NOT_FOUND: (
                    ImportFailureReason.SOURCE_NOT_FOUND
                ),
                AudioInspectionFailureReason.NOT_A_FILE: (
                    ImportFailureReason.SOURCE_NOT_A_FILE
                ),
                AudioInspectionFailureReason.ACCESS_DENIED: (
                    ImportFailureReason.SOURCE_UNREADABLE
                ),
            }.get(
                inspection.failure_reason,
                ImportFailureReason.INVALID_TEMPORARY_SONG,
            )
            raise _ItemFailure(
                reason,
                "The source file is no longer a valid readable MP3.",
            )
        return source, before, inspection.metadata

    def _snapshot(self, source: Path) -> _FileSnapshot:
        try:
            status = source.stat()
        except FileNotFoundError as exc:
            raise _ItemFailure(
                ImportFailureReason.SOURCE_NOT_FOUND,
                "The source file was not found.",
            ) from exc
        except OSError as exc:
            raise _ItemFailure(
                ImportFailureReason.SOURCE_UNREADABLE,
                "The source file could not be inspected.",
            ) from exc
        return _FileSnapshot.from_stat(status)

    def _source_changed(
        self,
        source: Path,
        expected: _FileSnapshot,
    ) -> bool:
        try:
            return self._snapshot(source) != expected
        except _ItemFailure:
            return True

    @staticmethod
    def _artwork_extension(artwork: EmbeddedArtwork | None) -> str | None:
        if artwork is None:
            return None
        if (
            artwork.mime_type == "image/jpeg"
            and artwork.data.startswith(b"\xff\xd8\xff")
        ):
            return ".jpg"
        if (
            artwork.mime_type == "image/png"
            and artwork.data.startswith(b"\x89PNG\r\n\x1a\n")
        ):
            return ".png"
        raise _ItemFailure(
            ImportFailureReason.INVALID_TEMPORARY_SONG,
            "The embedded artwork is no longer a validated JPEG or PNG.",
        )

    def _write_artwork(
        self,
        staging_path: Path,
        artwork: EmbeddedArtwork,
        *,
        is_cancelled: CancellationCallback | None,
        progress_callback: Callable[[int, int], None] | None,
    ) -> str:
        digest = hashlib.sha256()
        written = 0
        try:
            with staging_path.open("xb") as destination:
                view = memoryview(artwork.data)
                for offset in range(
                    0,
                    len(view),
                    FILE_STREAM_CHUNK_SIZE,
                ):
                    if self._cancel_requested(is_cancelled):
                        raise FileTransferCancelled
                    block = view[offset : offset + FILE_STREAM_CHUNK_SIZE]
                    destination.write(block)
                    digest.update(block)
                    written += len(block)
                    if progress_callback is not None:
                        progress_callback(written, len(view))
                destination.flush()
                os.fsync(destination.fileno())
            if written != len(artwork.data):
                raise OSError("artwork byte count mismatch")
            return digest.hexdigest()
        except FileTransferCancelled:
            raise
        except OSError as exc:
            raise _ItemFailure(
                ImportFailureReason.ARTWORK_WRITE_FAILED,
                "The embedded artwork could not be persisted.",
            ) from exc

    def _commit_staged_asset(
        self,
        staging_relative: PurePosixPath,
        final_relative: PurePosixPath,
        owned_paths: set[Path],
        *,
        failure_reason: ImportFailureReason,
    ) -> None:
        staging = self._repository.resolve_managed_asset_path(
            staging_relative
        )
        final = self._repository.resolve_managed_asset_path(final_relative)
        if final.exists():
            raise _ItemFailure(
                ImportFailureReason.PATH_CONFLICT,
                "An import asset path already exists.",
            )
        try:
            staging.rename(final)
        except FileExistsError as exc:
            raise _ItemFailure(
                ImportFailureReason.PATH_CONFLICT,
                "An import asset path already exists.",
            ) from exc
        except OSError as exc:
            message = (
                "The managed audio could not be committed."
                if failure_reason is ImportFailureReason.COPY_FAILED
                else "The embedded artwork could not be committed."
            )
            raise _ItemFailure(failure_reason, message) from exc
        owned_paths.discard(staging)
        owned_paths.add(final)

    def _cleanup_failed_operation(
        self,
        operation: ImportOperation,
        owned_paths: set[Path],
    ) -> None:
        cleanup_failed = False
        for path in tuple(owned_paths):
            try:
                path.unlink(missing_ok=True)
                owned_paths.discard(path)
            except OSError:
                cleanup_failed = True
                self._logger.exception(
                    "Import compensation could not remove an owned asset "
                    "operation_id=%s",
                    operation.operation_id,
                )
        if cleanup_failed:
            return
        try:
            self._repository.delete_import_operation(operation.operation_id)
        except Exception:
            self._logger.exception(
                "Import compensation could not remove operation_id=%s",
                operation.operation_id,
            )

    @staticmethod
    def _unlink_paths(paths: tuple[Path, ...]) -> list[OSError]:
        errors: list[OSError] = []
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                errors.append(exc)
        return errors

    def _restore_removed_assets(
        self,
        moved: list[tuple[Path, Path]],
    ) -> None:
        errors: list[OSError] = []
        for original, staged in reversed(moved):
            try:
                if staged.exists():
                    staged.rename(original)
            except OSError as exc:
                errors.append(exc)
                self._logger.exception(
                    "A staged user-song asset could not be restored"
                )
        if errors:
            raise UserSongAssetCompensationError(
                "A failed song removal could not restore every managed asset."
            )

    @staticmethod
    def _remove_empty_directory(directory: Path) -> None:
        try:
            directory.rmdir()
        except FileNotFoundError:
            return
        except OSError:
            return

    def _emit_progress(
        self,
        callback: ProgressCallback | None,
        **values: object,
    ) -> None:
        if callback is None:
            return
        try:
            callback(ImportProgress(**values))
        except Exception:
            self._logger.debug(
                "User import progress callback failed",
                exc_info=True,
            )

    def _emit_item_result(
        self,
        callback: ItemResultCallback | None,
        index: int,
        result: ImportItemResult,
    ) -> None:
        if callback is None:
            return
        try:
            callback(index, result)
        except Exception:
            self._logger.debug(
                "User import item-result callback failed",
                exc_info=True,
            )

    def _cancel_requested(
        self,
        callback: CancellationCallback | None,
    ) -> bool:
        if callback is None:
            return False
        try:
            return bool(callback())
        except Exception:
            self._logger.debug(
                "User import cancellation callback failed",
                exc_info=True,
            )
            return False

    def _utc_now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime):
            raise TypeError("clock must return datetime")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _failed_result(
        song: TemporarySong,
        reason: ImportFailureReason,
        message: str,
        *,
        source_path: Path | None = None,
    ) -> ImportItemResult:
        return ImportItemResult(
            temporary_identity=song.identity,
            source_path=source_path or song.file_path,
            status=ImportItemStatus.FAILED,
            failure_reason=reason,
            message=message,
        )

    @staticmethod
    def _cancelled_result(
        song: TemporarySong,
        *,
        source_path: Path | None = None,
    ) -> ImportItemResult:
        return ImportItemResult(
            temporary_identity=song.identity,
            source_path=source_path or song.file_path,
            status=ImportItemStatus.CANCELLED,
            failure_reason=ImportFailureReason.CANCELLED,
            message="The import was cancelled.",
        )

    def _log_batch(self, result: ImportBatchResult) -> None:
        self._logger.info(
            "User import batch total=%d imported=%d duplicate=%d failed=%d "
            "cancelled=%d",
            result.total_count,
            result.imported_count,
            result.duplicate_count,
            result.failed_count,
            result.cancelled_count,
        )
