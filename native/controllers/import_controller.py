from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final, Protocol

from PySide6.QtCore import (
    QObject,
    Property,
    QStandardPaths,
    QThread,
    Qt,
    Signal,
    Slot,
)

from native.core.errors import (
    UserLibraryError,
    UserSongConflictError,
    UserSongPathError,
)
from native.domain.audio import AudioInspectionFailureReason
from native.domain.external_input import (
    ExternalInputRejectionReason,
    ExternalInputResult,
)
from native.domain.song import TemporarySong
from native.domain.user_import import (
    ImportBatchResult,
    ImportFailureReason,
    ImportItemResult,
    ImportItemStatus,
    ImportPhase,
    ImportProgress,
    UserImportRequest,
)
from native.domain.user_import_workflow import (
    ImportPreviewItem,
    ImportPreviewStatus,
    ImportResultCategory,
    ImportResultEntry,
    ImportWorkflowState,
)
from native.domain.user_library import (
    FileFingerprint,
    UserSongStorageMode,
    canonical_reference_location_key,
)
from native.models.favorite_song_list_model import FavoriteSongListModel
from native.models.import_batch_preview_model import ImportBatchPreviewModel
from native.models.import_result_model import ImportResultModel
from native.models.library_summary_adapter import LibrarySummaryAdapter
from native.models.recent_song_list_model import RecentSongListModel
from native.models.unified_song_list_model import UnifiedSongListModel
from native.models.user_song_list_model import UserSongListModel
from native.repositories.user_library import UserLibraryRepository
from native.services.external_audio import (
    resolve_external_directory,
    resolve_inputs,
)
from native.services.file_fingerprint import (
    FileFingerprintReadError,
    FileTransferCancelled,
    hash_file_sha256,
)
from native.services.mp3_metadata import AudioMetadataReader
from native.services.user_import import UserImportService


IMPORT_FILE_DIALOG_FILTER: Final = "MP3 音频 (*.mp3);;所有文件 (*)"
_PROGRESS_EMIT_INTERVAL_SECONDS: Final = 0.05


class ImportDialogAdapter(Protocol):
    def select_files(
        self,
        *,
        initial_directory: Path,
    ) -> Sequence[str | Path]: ...

    def select_folder(
        self,
        *,
        initial_directory: Path,
    ) -> str | Path | None: ...


class NativeImportDialogAdapter:
    def select_files(
        self,
        *,
        initial_directory: Path,
    ) -> Sequence[str | Path]:
        from PySide6.QtWidgets import QFileDialog

        selected, unused_filter = QFileDialog.getOpenFileNames(
            None,
            "选择要导入的歌曲",
            str(initial_directory),
            IMPORT_FILE_DIALOG_FILTER,
        )
        return tuple(selected)

    def select_folder(
        self,
        *,
        initial_directory: Path,
    ) -> str | Path | None:
        from PySide6.QtWidgets import QFileDialog

        selected = QFileDialog.getExistingDirectory(
            None,
            "选择要导入的文件夹",
            str(initial_directory),
            QFileDialog.Option.ShowDirsOnly,
        )
        return selected or None


def _default_import_directories() -> tuple[Path, ...]:
    candidates: list[Path] = []
    for location in (
        QStandardPaths.StandardLocation.MusicLocation,
        QStandardPaths.StandardLocation.HomeLocation,
    ):
        value = QStandardPaths.writableLocation(location)
        if value:
            candidates.append(Path(value))
    if not candidates:
        candidates.append(Path.home())
    return tuple(candidates)


def _display_name(path: Path | None, original_input: str) -> str:
    if path is not None and path.name:
        return path.name
    normalized = original_input.replace("\\", "/").rstrip("/")
    return normalized.rsplit("/", 1)[-1] or "未命名项目"


def _format_name(path: Path | None, original_input: str = "") -> str:
    suffix = path.suffix if path is not None else Path(original_input).suffix
    return suffix.lstrip(".").upper() if suffix else "未知"


def _rejected_status(
    reason: ExternalInputRejectionReason | AudioInspectionFailureReason,
) -> ImportPreviewStatus:
    if reason is ExternalInputRejectionReason.UNSUPPORTED_EXTENSION:
        return ImportPreviewStatus.UNSUPPORTED_FORMAT
    if reason in {
        ExternalInputRejectionReason.ACCESS_DENIED,
        AudioInspectionFailureReason.ACCESS_DENIED,
    }:
        return ImportPreviewStatus.UNREADABLE
    if reason in {
        AudioInspectionFailureReason.INVALID_MP3,
        AudioInspectionFailureReason.UNSUPPORTED_AUDIO,
        AudioInspectionFailureReason.METADATA_READ_FAILED,
    }:
        return ImportPreviewStatus.METADATA_FAILED
    if reason in {
        ExternalInputRejectionReason.NOT_FOUND,
        ExternalInputRejectionReason.NOT_A_FILE_OR_DIRECTORY,
        ExternalInputRejectionReason.DIRECTORY_NOT_FOUND,
        ExternalInputRejectionReason.INVALID_PATH,
        ExternalInputRejectionReason.EMPTY_DIRECTORY,
        ExternalInputRejectionReason.NO_SUPPORTED_FILES,
        AudioInspectionFailureReason.NOT_FOUND,
        AudioInspectionFailureReason.NOT_A_FILE,
    }:
        return ImportPreviewStatus.INVALID_PATH
    return ImportPreviewStatus.CHECK_FAILED


def _reason_text(
    status: ImportPreviewStatus,
    *,
    empty_directory: bool = False,
) -> str:
    messages = {
        ImportPreviewStatus.LIBRARY_DUPLICATE: "曲库中已经存在相同歌曲。",
        ImportPreviewStatus.BATCH_DUPLICATE: "本批次已经包含相同歌曲，只会处理一次。",
        ImportPreviewStatus.UNSUPPORTED_FORMAT: "此文件格式不受支持；当前仅支持 MP3。",
        ImportPreviewStatus.UNREADABLE: "文件不可读取，请检查访问权限。",
        ImportPreviewStatus.METADATA_FAILED: "无法读取有效的 MP3 歌曲信息。",
        ImportPreviewStatus.INVALID_PATH: (
            "文件夹为空或没有可检查的歌曲。"
            if empty_directory
            else "文件或文件夹路径当前无效。"
        ),
        ImportPreviewStatus.CHECK_FAILED: "检查未完成，请稍后重试。",
    }
    return messages.get(status, "")


class _PreviewWorker(QObject):
    scanned = Signal(object)
    itemChecking = Signal(int)
    itemChecked = Signal(int, object)
    progress = Signal(int, int, str, float, str)
    completed = Signal(bool)
    failed = Signal(str)
    finished = Signal()

    def __init__(
        self,
        *,
        inputs: tuple[str | Path, ...],
        folder: bool,
        cwd: Path,
        storage_mode: UserSongStorageMode,
        repository: UserLibraryRepository,
        metadata_reader: AudioMetadataReader,
        cancel_event: threading.Event,
        logger: logging.Logger,
    ) -> None:
        super().__init__()
        self._inputs = inputs
        self._folder = folder
        self._cwd = cwd
        self._storage_mode = storage_mode
        self._repository = repository
        self._metadata_reader = metadata_reader
        self._cancel_event = cancel_event
        self._logger = logger
        self._last_progress_at = 0.0

    @Slot()
    def run(self) -> None:
        try:
            self.progress.emit(0, 0, "", 0.0, "正在扫描文件")
            result = (
                resolve_external_directory(
                    self._inputs[0],
                    cwd=self._cwd,
                    recursive=False,
                )
                if self._folder
                else resolve_inputs(
                    self._inputs,
                    cwd=self._cwd,
                    recursive=False,
                )
            )
            items = self._initial_items(result)
            self.scanned.emit(list(items))
            if self._cancel_event.is_set():
                self.completed.emit(True)
                return
            if not self._repository.initialized:
                self._repository.initialize()

            first_by_fingerprint: dict[FileFingerprint, int] = {}
            candidate_rows = [
                index
                for index, item in enumerate(items)
                if item.status is ImportPreviewStatus.WAITING
            ]
            total = len(candidate_rows)
            for completed, row in enumerate(candidate_rows):
                if self._cancel_event.is_set():
                    self.completed.emit(True)
                    return
                item = items[row]
                assert item.temporary_song is not None
                self.itemChecking.emit(row)
                self.progress.emit(
                    completed,
                    total,
                    item.display_name,
                    0.0,
                    "正在读取歌曲信息",
                )
                checked = self._inspect_one(
                    item,
                    completed=completed,
                    total=total,
                    first_by_fingerprint=first_by_fingerprint,
                )
                items[row] = checked
                self.itemChecked.emit(row, checked)
                self.progress.emit(
                    completed + 1,
                    total,
                    item.display_name,
                    1.0,
                    "正在检查重复项",
                )
            self.completed.emit(False)
        except FileTransferCancelled:
            self.completed.emit(True)
        except Exception:
            self._logger.exception("Import preview worker failed")
            self.failed.emit("无法完成导入预览，请稍后重试。")
        finally:
            self.finished.emit()

    def _initial_items(
        self,
        result: ExternalInputResult,
    ) -> list[ImportPreviewItem]:
        items = [
            ImportPreviewItem(
                display_name=song.file_path.name,
                format_name=_format_name(song.file_path),
                storage_mode=self._storage_mode,
                status=ImportPreviewStatus.WAITING,
                included=False,
                temporary_song=song,
            )
            for song in result.songs
        ]
        items.extend(
            ImportPreviewItem(
                display_name=item.normalized_path.name,
                format_name=_format_name(item.normalized_path),
                storage_mode=self._storage_mode,
                status=ImportPreviewStatus.BATCH_DUPLICATE,
                reason=_reason_text(ImportPreviewStatus.BATCH_DUPLICATE),
                included=False,
            )
            for item in result.duplicates
        )
        for item in (*result.rejected, *result.errors):
            status = _rejected_status(item.reason)
            empty_directory = item.reason in {
                ExternalInputRejectionReason.EMPTY_DIRECTORY,
                ExternalInputRejectionReason.NO_SUPPORTED_FILES,
            }
            items.append(
                ImportPreviewItem(
                    display_name=_display_name(
                        item.normalized_path,
                        item.original_input,
                    ),
                    format_name=_format_name(
                        item.normalized_path,
                        item.original_input,
                    ),
                    storage_mode=self._storage_mode,
                    status=status,
                    reason=_reason_text(
                        status,
                        empty_directory=empty_directory,
                    ),
                    included=False,
                )
            )
        return items

    def _inspect_one(
        self,
        item: ImportPreviewItem,
        *,
        completed: int,
        total: int,
        first_by_fingerprint: dict[FileFingerprint, int],
    ) -> ImportPreviewItem:
        song = item.temporary_song
        assert song is not None
        source = song.file_path
        try:
            before = source.stat()
            inspection = self._metadata_reader.inspect(source)
        except PermissionError:
            return replace(
                item,
                status=ImportPreviewStatus.UNREADABLE,
                reason=_reason_text(ImportPreviewStatus.UNREADABLE),
                included=False,
            )
        except Exception:
            self._logger.exception(
                "Import preview inspection raised file=%s",
                source.name,
            )
            return replace(
                item,
                status=ImportPreviewStatus.CHECK_FAILED,
                reason=_reason_text(ImportPreviewStatus.CHECK_FAILED),
                included=False,
            )
        if not inspection.succeeded or inspection.metadata is None:
            status = _rejected_status(
                inspection.failure_reason
                or AudioInspectionFailureReason.METADATA_READ_FAILED
            )
            return replace(
                item,
                status=status,
                reason=_reason_text(status),
                included=False,
            )
        metadata = inspection.metadata
        inspected_song = replace(
            song,
            display_title=metadata.title,
            metadata=metadata,
            inspection_warnings=inspection.warnings,
        )
        populated = replace(
            item,
            title=metadata.title,
            artist=metadata.display_artist,
            album=metadata.album or "",
            duration_ms=metadata.duration_ms,
            temporary_song=inspected_song,
        )
        try:
            after_inspection = source.stat()
            if after_inspection.st_size != before.st_size or (
                after_inspection.st_mtime_ns != before.st_mtime_ns
            ):
                return replace(
                    populated,
                    status=ImportPreviewStatus.CHECK_FAILED,
                    reason="文件在检查期间发生了变化，请重新选择。",
                    included=False,
                )
            if self._storage_mode is UserSongStorageMode.REFERENCE:
                existing_location = self._repository.find_by_location_key(
                    canonical_reference_location_key(source)
                )
                if existing_location:
                    return replace(
                        populated,
                        status=ImportPreviewStatus.LIBRARY_DUPLICATE,
                        reason=_reason_text(
                            ImportPreviewStatus.LIBRARY_DUPLICATE
                        ),
                        included=False,
                    )
            self.progress.emit(
                completed,
                total,
                item.display_name,
                0.0,
                "正在检查重复项",
            )
            fingerprint = hash_file_sha256(
                source,
                expected_size=before.st_size,
                progress_callback=lambda current, byte_total: (
                    self._emit_hash_progress(
                        completed,
                        total,
                        item.display_name,
                        current,
                        byte_total,
                    )
                ),
                is_cancelled=self._cancel_event.is_set,
            )
            after = source.stat()
            if (
                after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns
            ):
                return replace(
                    populated,
                    status=ImportPreviewStatus.CHECK_FAILED,
                    reason="文件在检查期间发生了变化，请重新选择。",
                    included=False,
                )
            if self._repository.find_by_fingerprint(fingerprint):
                return replace(
                    populated,
                    status=ImportPreviewStatus.LIBRARY_DUPLICATE,
                    reason=_reason_text(
                        ImportPreviewStatus.LIBRARY_DUPLICATE
                    ),
                    included=False,
                )
            if fingerprint in first_by_fingerprint:
                return replace(
                    populated,
                    status=ImportPreviewStatus.BATCH_DUPLICATE,
                    reason=_reason_text(ImportPreviewStatus.BATCH_DUPLICATE),
                    included=False,
                )
            first_by_fingerprint[fingerprint] = completed
            return replace(
                populated,
                status=ImportPreviewStatus.IMPORTABLE,
                reason="检查通过，可以导入。",
                included=True,
            )
        except FileTransferCancelled:
            raise
        except (FileFingerprintReadError, PermissionError):
            return replace(
                populated,
                status=ImportPreviewStatus.UNREADABLE,
                reason=_reason_text(ImportPreviewStatus.UNREADABLE),
                included=False,
            )
        except (FileNotFoundError, OSError):
            return replace(
                populated,
                status=ImportPreviewStatus.INVALID_PATH,
                reason=_reason_text(ImportPreviewStatus.INVALID_PATH),
                included=False,
            )
        except Exception:
            self._logger.exception(
                "Import preview duplicate check failed file=%s",
                source.name,
            )
            return replace(
                populated,
                status=ImportPreviewStatus.CHECK_FAILED,
                reason=_reason_text(ImportPreviewStatus.CHECK_FAILED),
                included=False,
            )

    def _emit_hash_progress(
        self,
        completed: int,
        total: int,
        name: str,
        current_bytes: int,
        total_bytes: int,
    ) -> None:
        now = time.monotonic()
        if current_bytes < total_bytes and (
            now - self._last_progress_at < _PROGRESS_EMIT_INTERVAL_SECONDS
        ):
            return
        self._last_progress_at = now
        fraction = (
            0.0 if total_bytes <= 0 else min(1.0, current_bytes / total_bytes)
        )
        self.progress.emit(
            completed,
            total,
            name,
            fraction,
            "正在检查重复项",
        )


class _ImportWorker(QObject):
    progress = Signal(object)
    itemCompleted = Signal(object)
    completed = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(
        self,
        *,
        service: UserImportService,
        request: UserImportRequest,
        cancel_event: threading.Event,
        logger: logging.Logger,
    ) -> None:
        super().__init__()
        self._service = service
        self._request = request
        self._cancel_event = cancel_event
        self._logger = logger
        self._last_progress_at = 0.0
        self._last_phase: ImportPhase | None = None
        self._last_completed = -1

    @Slot()
    def run(self) -> None:
        try:
            result = self._service.import_songs(
                self._request,
                progress_callback=self._relay_progress,
                item_result_callback=(
                    lambda unused_index, item: self.itemCompleted.emit(item)
                ),
                is_cancelled=self._cancel_event.is_set,
            )
            self.completed.emit(result)
        except Exception:
            self._logger.exception("Import background worker failed")
            self.failed.emit("导入任务未能完成，请查看日志后重试。")
        finally:
            self.finished.emit()

    def _relay_progress(self, progress: ImportProgress) -> None:
        now = time.monotonic()
        important = (
            progress.phase is not self._last_phase
            or progress.completed_items != self._last_completed
            or progress.phase is ImportPhase.COMPLETED
        )
        if not important and (
            now - self._last_progress_at < _PROGRESS_EMIT_INTERVAL_SECONDS
        ):
            return
        self._last_progress_at = now
        self._last_phase = progress.phase
        self._last_completed = progress.completed_items
        self.progress.emit(progress)


class _MaintenanceWorker(QObject):
    completed = Signal(str, str, bool, str)
    failed = Signal(str, str, str)
    finished = Signal()

    def __init__(
        self,
        *,
        service: UserImportService,
        action: str,
        public_id: str,
        new_path: Path | None,
        logger: logging.Logger,
    ) -> None:
        super().__init__()
        self._service = service
        self._action = action
        self._public_id = public_id
        self._new_path = new_path
        self._logger = logger

    @Slot()
    def run(self) -> None:
        try:
            if self._action == "relocate":
                assert self._new_path is not None
                self._service.relocate_reference_song(
                    self._public_id,
                    self._new_path,
                )
                message = "歌曲文件已重新定位。"
                changed = True
            elif self._action == "delete":
                changed = self._service.remove_user_song(self._public_id)
                message = (
                    "歌曲已从曲库移除。"
                    if changed
                    else "歌曲记录已经不存在。"
                )
            else:
                raise ValueError("unknown maintenance action")
            self.completed.emit(
                self._action,
                self._public_id,
                changed,
                message,
            )
        except Exception as exc:
            self._logger.exception(
                "User-song maintenance failed action=%s public_id=%s",
                self._action,
                self._public_id,
            )
            self.failed.emit(
                self._action,
                self._public_id,
                self._public_message(exc),
            )
        finally:
            self.finished.emit()

    def _public_message(self, error: Exception) -> str:
        if self._action == "relocate":
            if isinstance(error, UserSongConflictError):
                return "所选文件与原歌曲内容不匹配，原记录未更改。"
            if isinstance(error, UserSongPathError):
                return "所选文件不可读取或不是有效的 MP3，原记录未更改。"
            return "重新定位失败，原歌曲记录保持不变。"
        if isinstance(error, UserLibraryError):
            return "无法安全移除歌曲；曲库和文件已尽量恢复到原状态。"
        return "无法安全移除歌曲，请查看日志后重试。"


class ImportController(QObject):
    stateChanged = Signal()
    storageModeChanged = Signal()
    progressChanged = Signal()
    liveSummaryChanged = Signal()
    messageChanged = Signal()
    activeTaskChanged = Signal()
    canConfirmChanged = Signal()
    exitPromptChanged = Signal()
    exitAuthorizedChanged = Signal()

    maintenanceStarted = Signal(str)
    maintenanceFinished = Signal(str, bool, str)
    exitReady = Signal()

    _ALLOWED_TRANSITIONS: Final = {
        ImportWorkflowState.IDLE: {ImportWorkflowState.SELECTING},
        ImportWorkflowState.SELECTING: {
            ImportWorkflowState.IDLE,
            ImportWorkflowState.INSPECTING,
            ImportWorkflowState.FAILED,
        },
        ImportWorkflowState.INSPECTING: {
            ImportWorkflowState.PREVIEW,
            ImportWorkflowState.CANCELLING,
            ImportWorkflowState.FAILED,
        },
        ImportWorkflowState.PREVIEW: {
            ImportWorkflowState.IDLE,
            ImportWorkflowState.IMPORTING,
        },
        ImportWorkflowState.IMPORTING: {
            ImportWorkflowState.CANCELLING,
            ImportWorkflowState.COMPLETED,
            ImportWorkflowState.FAILED,
        },
        ImportWorkflowState.CANCELLING: {
            ImportWorkflowState.IDLE,
            ImportWorkflowState.COMPLETED,
            ImportWorkflowState.FAILED,
        },
        ImportWorkflowState.COMPLETED: {
            ImportWorkflowState.IDLE,
            ImportWorkflowState.SELECTING,
        },
        ImportWorkflowState.FAILED: {
            ImportWorkflowState.IDLE,
            ImportWorkflowState.SELECTING,
        },
    }

    def __init__(
        self,
        service: UserImportService,
        repository: UserLibraryRepository,
        metadata_reader: AudioMetadataReader,
        user_songs_model: UserSongListModel,
        unified_songs_model: UnifiedSongListModel,
        library_summary: LibrarySummaryAdapter,
        favorite_songs_model: FavoriteSongListModel,
        recent_songs_model: RecentSongListModel,
        *,
        dialog_adapter: ImportDialogAdapter | None = None,
        dialog_directories: Callable[[], Sequence[Path]] | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._repository = repository
        self._metadata_reader = metadata_reader
        self._user_songs_model = user_songs_model
        self._unified_songs_model = unified_songs_model
        self._library_summary = library_summary
        self._favorite_songs_model = favorite_songs_model
        self._recent_songs_model = recent_songs_model
        self._dialog_adapter = dialog_adapter or NativeImportDialogAdapter()
        self._dialog_directories = dialog_directories or _default_import_directories
        self._logger = logger or logging.getLogger(__name__)

        self._preview_model = ImportBatchPreviewModel(parent=self)
        self._result_model = ImportResultModel(parent=self)
        self._state = ImportWorkflowState.IDLE
        self._storage_mode = UserSongStorageMode.REFERENCE
        self._thread: QThread | None = None
        self._worker: QObject | None = None
        self._cancel_event: threading.Event | None = None
        self._task_kind = ""
        self._last_directory: Path | None = None
        self._current_stage = ""
        self._current_file = ""
        self._processed_count = 0
        self._total_count = 0
        self._overall_progress = 0.0
        self._last_message = ""
        self._live_success_count = 0
        self._live_duplicate_count = 0
        self._live_skipped_count = 0
        self._live_failed_count = 0
        self._exit_prompt = False
        self._exit_after_task = False
        self._exit_authorized = False
        self._preview_model.includedImportableCountChanged.connect(
            self.canConfirmChanged.emit
        )

    def get_state(self) -> str:
        return self._state.value

    state = Property(str, get_state, notify=stateChanged, final=True)

    def get_storage_mode(self) -> str:
        return self._storage_mode.value

    storageMode = Property(
        str,
        get_storage_mode,
        notify=storageModeChanged,
        final=True,
    )

    def get_preview_model(self) -> QObject:
        return self._preview_model

    previewModel = Property(QObject, get_preview_model, constant=True, final=True)

    def get_result_model(self) -> QObject:
        return self._result_model

    resultModel = Property(QObject, get_result_model, constant=True, final=True)

    def get_has_active_task(self) -> bool:
        return self._thread is not None

    hasActiveTask = Property(
        bool,
        get_has_active_task,
        notify=activeTaskChanged,
        final=True,
    )

    def get_busy(self) -> bool:
        return self._state in {
            ImportWorkflowState.INSPECTING,
            ImportWorkflowState.IMPORTING,
            ImportWorkflowState.CANCELLING,
        }

    busy = Property(bool, get_busy, notify=stateChanged, final=True)

    def get_can_confirm(self) -> bool:
        return (
            self._state is ImportWorkflowState.PREVIEW
            and not self.get_has_active_task()
            and self._preview_model.get_included_importable_count() > 0
        )

    canConfirm = Property(
        bool,
        get_can_confirm,
        notify=canConfirmChanged,
        final=True,
    )

    def get_current_stage(self) -> str:
        return self._current_stage

    currentStage = Property(str, get_current_stage, notify=progressChanged, final=True)

    def get_current_file(self) -> str:
        return self._current_file

    currentFile = Property(str, get_current_file, notify=progressChanged, final=True)

    def get_processed_count(self) -> int:
        return self._processed_count

    processedCount = Property(int, get_processed_count, notify=progressChanged, final=True)

    def get_total_count(self) -> int:
        return self._total_count

    totalCount = Property(int, get_total_count, notify=progressChanged, final=True)

    def get_overall_progress(self) -> float:
        return self._overall_progress

    overallProgress = Property(float, get_overall_progress, notify=progressChanged, final=True)

    def get_last_message(self) -> str:
        return self._last_message

    lastMessage = Property(str, get_last_message, notify=messageChanged, final=True)

    def get_success_count(self) -> int:
        return self._live_success_count

    successCount = Property(
        int,
        get_success_count,
        notify=liveSummaryChanged,
        final=True,
    )

    def get_duplicate_count(self) -> int:
        return self._live_duplicate_count

    duplicateCount = Property(
        int,
        get_duplicate_count,
        notify=liveSummaryChanged,
        final=True,
    )

    def get_skipped_count(self) -> int:
        return self._live_skipped_count

    skippedCount = Property(
        int,
        get_skipped_count,
        notify=liveSummaryChanged,
        final=True,
    )

    def get_failed_count(self) -> int:
        return self._live_failed_count

    failedCount = Property(
        int,
        get_failed_count,
        notify=liveSummaryChanged,
        final=True,
    )

    def get_exit_prompt(self) -> bool:
        return self._exit_prompt

    exitPrompt = Property(bool, get_exit_prompt, notify=exitPromptChanged, final=True)

    def get_exit_authorized(self) -> bool:
        return self._exit_authorized

    exitAuthorized = Property(
        bool,
        get_exit_authorized,
        notify=exitAuthorizedChanged,
        final=True,
    )

    def _transition(self, state: ImportWorkflowState) -> bool:
        if not isinstance(state, ImportWorkflowState):
            raise TypeError("state must be ImportWorkflowState")
        if state is self._state:
            return False
        if state not in self._ALLOWED_TRANSITIONS[self._state]:
            self._logger.warning(
                "Rejected import state transition %s -> %s",
                self._state.value,
                state.value,
            )
            return False
        self._state = state
        self.stateChanged.emit()
        self.canConfirmChanged.emit()
        return True

    @Slot(result=bool)
    def openFlow(self) -> bool:
        if self.get_has_active_task():
            return False
        if self._state in {
            ImportWorkflowState.COMPLETED,
            ImportWorkflowState.FAILED,
        }:
            if not self._transition(ImportWorkflowState.IDLE):
                return False
        if self._state is not ImportWorkflowState.IDLE:
            return False
        self._preview_model.clear()
        self._result_model.clear()
        self._set_message("")
        self._reset_progress()
        return self._transition(ImportWorkflowState.SELECTING)

    @Slot(str, result=bool)
    def setStorageMode(self, value: str) -> bool:
        if self._state is not ImportWorkflowState.SELECTING:
            return False
        try:
            parsed = UserSongStorageMode(value)
        except (TypeError, ValueError):
            return False
        if parsed is self._storage_mode:
            return False
        self._storage_mode = parsed
        self.storageModeChanged.emit()
        return True

    @Slot(result=bool)
    def selectFiles(self) -> bool:
        if self._state is not ImportWorkflowState.SELECTING:
            return False
        initial = self._initial_directory()
        try:
            selected = tuple(
                self._dialog_adapter.select_files(initial_directory=initial)
            )
        except Exception:
            self._logger.exception("Import file dialog failed")
            self._set_message("无法打开文件选择器。")
            self._transition(ImportWorkflowState.FAILED)
            return False
        if not selected:
            return False
        self._remember_selection(selected)
        return self._start_preview(selected, folder=False, cwd=initial)

    @Slot(result=bool)
    def selectFolder(self) -> bool:
        if self._state is not ImportWorkflowState.SELECTING:
            return False
        initial = self._initial_directory()
        try:
            selected = self._dialog_adapter.select_folder(
                initial_directory=initial
            )
        except Exception:
            self._logger.exception("Import folder dialog failed")
            self._set_message("无法打开文件夹选择器。")
            self._transition(ImportWorkflowState.FAILED)
            return False
        if selected is None or not str(selected):
            return False
        self._remember_selection((selected,))
        return self._start_preview((selected,), folder=True, cwd=initial)

    def inspect_paths_for_diagnostics(
        self,
        paths: tuple[Path, ...],
        *,
        storage_mode: UserSongStorageMode,
        folder: bool = False,
    ) -> bool:
        """Drive the formal controller from explicit source-smoke inputs."""

        if (
            type(paths) is not tuple
            or not paths
            or any(not isinstance(path, Path) or not path.is_absolute() for path in paths)
            or not isinstance(storage_mode, UserSongStorageMode)
            or type(folder) is not bool
        ):
            raise ValueError("diagnostic import paths must be absolute Paths")
        if folder and len(paths) != 1:
            raise ValueError("folder diagnostics require exactly one path")
        if not self.openFlow():
            return False
        if storage_mode is not self._storage_mode:
            self.setStorageMode(storage_mode.value)
        self._remember_selection(paths)
        return self._start_preview(
            tuple(paths),
            folder=folder,
            cwd=paths[0].parent,
        )

    def _start_preview(
        self,
        inputs: tuple[str | Path, ...],
        *,
        folder: bool,
        cwd: Path,
    ) -> bool:
        if not self._transition(ImportWorkflowState.INSPECTING):
            return False
        self._preview_model.clear()
        self._reset_progress(stage="正在扫描文件")
        cancel_event = threading.Event()
        worker = _PreviewWorker(
            inputs=inputs,
            folder=folder,
            cwd=cwd,
            storage_mode=self._storage_mode,
            repository=self._repository,
            metadata_reader=self._metadata_reader,
            cancel_event=cancel_event,
            logger=self._logger.getChild("preview_worker"),
        )
        worker.scanned.connect(self._on_preview_scanned)
        worker.itemChecking.connect(self._on_preview_item_checking)
        worker.itemChecked.connect(self._on_preview_item_checked)
        worker.progress.connect(self._on_preview_progress)
        worker.completed.connect(self._on_preview_completed)
        worker.failed.connect(self._on_task_failed)
        self._start_worker(worker, cancel_event, "preview")
        return True

    @Slot(result=bool)
    def confirmImport(self) -> bool:
        if not self.get_can_confirm() or self.get_has_active_task():
            return False
        songs = tuple(
            song
            for song in self._preview_model.included_songs()
            if isinstance(song, TemporarySong)
        )
        if not songs:
            return False
        request = UserImportRequest(songs, self._storage_mode)
        if not self._transition(ImportWorkflowState.IMPORTING):
            return False
        self._reset_progress(stage="正在读取歌曲信息", total=len(songs))
        self._initialize_live_summary()
        cancel_event = threading.Event()
        worker = _ImportWorker(
            service=self._service,
            request=request,
            cancel_event=cancel_event,
            logger=self._logger.getChild("import_worker"),
        )
        worker.progress.connect(self._on_import_progress)
        worker.itemCompleted.connect(self._on_import_item_completed)
        worker.completed.connect(self._on_import_completed)
        worker.failed.connect(self._on_task_failed)
        self._start_worker(worker, cancel_event, "import")
        return True

    @Slot(result=bool)
    def cancelFlow(self) -> bool:
        if self._state in {
            ImportWorkflowState.SELECTING,
            ImportWorkflowState.PREVIEW,
        }:
            self._preview_model.clear()
            self._result_model.clear()
            self._set_message("")
            self._reset_progress()
            return self._transition(ImportWorkflowState.IDLE)
        if self._state in {
            ImportWorkflowState.INSPECTING,
            ImportWorkflowState.IMPORTING,
        }:
            if not self._transition(ImportWorkflowState.CANCELLING):
                return False
            if self._cancel_event is not None:
                self._cancel_event.set()
            self._set_progress(stage="正在安全取消")
            return True
        if self._state in {
            ImportWorkflowState.COMPLETED,
            ImportWorkflowState.FAILED,
        }:
            self._result_model.clear()
            self._set_message("")
            self._reset_progress()
            return self._transition(ImportWorkflowState.IDLE)
        return False

    @Slot(str, result=bool)
    def relocateSong(self, public_id: str) -> bool:
        if self.get_has_active_task() or self._state is not ImportWorkflowState.IDLE:
            return False
        initial = self._initial_directory()
        try:
            selected = tuple(
                self._dialog_adapter.select_files(initial_directory=initial)
            )
        except Exception:
            self._logger.exception("Relocation file dialog failed")
            self.maintenanceFinished.emit(
                "relocate",
                False,
                "无法打开文件选择器。",
            )
            return False
        if not selected:
            return False
        new_path = Path(selected[0]).expanduser()
        if not new_path.is_absolute():
            new_path = initial / new_path
        self._remember_selection((new_path,))
        worker = _MaintenanceWorker(
            service=self._service,
            action="relocate",
            public_id=public_id,
            new_path=new_path.resolve(strict=False),
            logger=self._logger.getChild("relocate_worker"),
        )
        worker.completed.connect(self._on_maintenance_completed)
        worker.failed.connect(self._on_maintenance_failed)
        self.maintenanceStarted.emit("relocate")
        self._start_worker(worker, threading.Event(), "relocate")
        return True

    @Slot(str, result=bool)
    def deleteSong(self, public_id: str) -> bool:
        if self.get_has_active_task() or self._state is not ImportWorkflowState.IDLE:
            return False
        worker = _MaintenanceWorker(
            service=self._service,
            action="delete",
            public_id=public_id,
            new_path=None,
            logger=self._logger.getChild("delete_worker"),
        )
        worker.completed.connect(self._on_maintenance_completed)
        worker.failed.connect(self._on_maintenance_failed)
        self.maintenanceStarted.emit("delete")
        self._start_worker(worker, threading.Event(), "delete")
        return True

    @Slot()
    def requestExitConfirmation(self) -> None:
        if not self.get_has_active_task() or self._exit_prompt:
            return
        self._exit_prompt = True
        self.exitPromptChanged.emit()

    @Slot()
    def continueAfterExitPrompt(self) -> None:
        if not self._exit_prompt:
            return
        self._exit_prompt = False
        self.exitPromptChanged.emit()

    @Slot()
    def cancelAndExit(self) -> None:
        if not self.get_has_active_task():
            self._authorize_exit()
            return
        self._exit_after_task = True
        if self._exit_prompt:
            self._exit_prompt = False
            self.exitPromptChanged.emit()
        if self._state in {
            ImportWorkflowState.INSPECTING,
            ImportWorkflowState.IMPORTING,
        }:
            self.cancelFlow()
        elif self._cancel_event is not None:
            self._cancel_event.set()

    @Slot()
    def shutdown(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.wait()

    @Slot(object)
    def _on_preview_scanned(self, items: object) -> None:
        if not isinstance(items, list):
            self._on_task_failed("导入预览返回了无效数据。")
            return
        self._preview_model.replace_items(items)

    @Slot(int)
    def _on_preview_item_checking(self, row: int) -> None:
        if not 0 <= row < len(self._preview_model.items):
            return
        item = self._preview_model.items[row]
        self._preview_model.update_item(
            row,
            replace(
                item,
                status=ImportPreviewStatus.CHECKING,
                included=False,
            ),
        )

    @Slot(int, object)
    def _on_preview_item_checked(self, row: int, item: object) -> None:
        if isinstance(item, ImportPreviewItem):
            self._preview_model.update_item(row, item)

    @Slot(int, int, str, float, str)
    def _on_preview_progress(
        self,
        completed: int,
        total: int,
        name: str,
        item_fraction: float,
        stage: str,
    ) -> None:
        overall = (
            0.0
            if total <= 0
            else min(1.0, (completed + item_fraction) / total)
        )
        self._set_progress(
            stage=stage,
            current_file=name,
            processed=completed,
            total=total,
            overall=overall,
        )

    @Slot(bool)
    def _on_preview_completed(self, cancelled: bool) -> None:
        if cancelled or self._state is ImportWorkflowState.CANCELLING:
            self._preview_model.clear()
            self._set_message("")
            self._reset_progress()
            self._transition(ImportWorkflowState.IDLE)
            return
        self._set_progress(
            stage="检查完成",
            processed=self._total_count,
            overall=1.0,
        )
        self._transition(ImportWorkflowState.PREVIEW)

    @Slot(object)
    def _on_import_progress(self, value: object) -> None:
        if not isinstance(value, ImportProgress):
            return
        phase_labels = {
            ImportPhase.VALIDATING: "正在读取歌曲信息",
            ImportPhase.HASHING: "正在检查重复项",
            ImportPhase.COPYING: "正在复制歌曲",
            ImportPhase.WRITING_ARTWORK: "正在处理封面",
            ImportPhase.COMMITTING: "正在写入曲库",
            ImportPhase.COMPLETED: "正在完成",
        }
        item_fraction = (
            0.0
            if value.current_total_bytes <= 0
            else min(1.0, value.current_bytes / value.current_total_bytes)
        )
        overall = min(
            1.0,
            (value.completed_items + item_fraction) / value.total_items,
        )
        self._set_progress(
            stage=phase_labels[value.phase],
            current_file=value.current_name,
            processed=value.completed_items,
            total=value.total_items,
            overall=overall,
        )

    @Slot(object)
    def _on_import_item_completed(self, value: object) -> None:
        if not isinstance(value, ImportItemResult):
            return
        if value.status is ImportItemStatus.IMPORTED:
            self._live_success_count += 1
        elif value.status in {
            ImportItemStatus.DUPLICATE_LOCATION,
            ImportItemStatus.DUPLICATE_FINGERPRINT,
        }:
            self._live_duplicate_count += 1
        elif value.status is ImportItemStatus.FAILED:
            self._live_failed_count += 1
        self.liveSummaryChanged.emit()

    @Slot(object)
    def _on_import_completed(self, value: object) -> None:
        if not isinstance(value, ImportBatchResult):
            self._on_task_failed("导入任务返回了无效结果。")
            return
        result_entries = self._build_result_entries(value)
        self._result_model.replace_items(result_entries)
        if value.imported_count:
            self._refresh_after_import()
        self._set_progress(
            stage="已完成",
            processed=value.total_count,
            total=value.total_count,
            overall=1.0,
        )
        self._set_message(
            (
                "导入已取消；已完成的歌曲仍保留。"
                if value.was_cancelled
                else "导入批次已完成。"
            )
        )
        self._transition(ImportWorkflowState.COMPLETED)

    @Slot(str)
    def _on_task_failed(self, message: str) -> None:
        self._set_message(message)
        if self._state is not ImportWorkflowState.FAILED:
            self._transition(ImportWorkflowState.FAILED)

    @Slot(str, str, bool, str)
    def _on_maintenance_completed(
        self,
        action: str,
        public_id: str,
        changed: bool,
        message: str,
    ) -> None:
        if changed:
            if action == "relocate":
                self._user_songs_model.reloadSong(public_id)
            elif action == "delete":
                self._user_songs_model.removeSong(public_id)
            self._favorite_songs_model.refresh()
            self._recent_songs_model.refresh()
            self._library_summary.refresh()
        self.maintenanceFinished.emit(action, True, message)

    @Slot(str, str, str)
    def _on_maintenance_failed(
        self,
        action: str,
        unused_public_id: str,
        message: str,
    ) -> None:
        self.maintenanceFinished.emit(action, False, message)

    def _build_result_entries(
        self,
        batch: ImportBatchResult,
    ) -> list[ImportResultEntry]:
        by_identity = {
            item.temporary_identity: item for item in batch.items
        }
        entries: list[ImportResultEntry] = []
        for preview in self._preview_model.items:
            if preview.status is ImportPreviewStatus.IMPORTABLE:
                if not preview.included:
                    entries.append(
                        ImportResultEntry(
                            preview.display_name,
                            ImportResultCategory.USER_EXCLUDED,
                            "此项目已从本批次排除。",
                        )
                    )
                    continue
                song = preview.temporary_song
                result = (
                    None if song is None else by_identity.get(song.identity)
                )
                entries.append(self._entry_from_import_result(preview, result))
                continue
            category = {
                ImportPreviewStatus.LIBRARY_DUPLICATE: (
                    ImportResultCategory.EXISTING
                ),
                ImportPreviewStatus.BATCH_DUPLICATE: (
                    ImportResultCategory.BATCH_DUPLICATE
                ),
                ImportPreviewStatus.UNSUPPORTED_FORMAT: (
                    ImportResultCategory.UNSUPPORTED_FORMAT
                ),
                ImportPreviewStatus.UNREADABLE: ImportResultCategory.READ_FAILED,
                ImportPreviewStatus.METADATA_FAILED: (
                    ImportResultCategory.READ_FAILED
                ),
                ImportPreviewStatus.INVALID_PATH: ImportResultCategory.CHECK_FAILED,
                ImportPreviewStatus.CHECK_FAILED: ImportResultCategory.CHECK_FAILED,
                ImportPreviewStatus.WAITING: ImportResultCategory.CHECK_FAILED,
                ImportPreviewStatus.CHECKING: ImportResultCategory.CHECK_FAILED,
            }[preview.status]
            entries.append(
                ImportResultEntry(
                    preview.display_name,
                    category,
                    preview.reason or "此项目未导入。",
                )
            )
        return entries

    @staticmethod
    def _entry_from_import_result(
        preview: ImportPreviewItem,
        result: ImportItemResult | None,
    ) -> ImportResultEntry:
        if result is None:
            return ImportResultEntry(
                preview.display_name,
                ImportResultCategory.CHECK_FAILED,
                "没有收到此项目的导入结果。",
            )
        if result.status is ImportItemStatus.IMPORTED:
            category = ImportResultCategory.IMPORTED
            message = "歌曲已加入我的曲库。"
        elif result.status in {
            ImportItemStatus.DUPLICATE_LOCATION,
            ImportItemStatus.DUPLICATE_FINGERPRINT,
        }:
            category = ImportResultCategory.EXISTING
            message = "曲库中已经存在相同歌曲。"
        elif result.status is ImportItemStatus.CANCELLED:
            category = ImportResultCategory.CANCELLED
            message = "此项目因用户取消而未导入。"
        else:
            category = {
                ImportFailureReason.COPY_FAILED: ImportResultCategory.COPY_FAILED,
                ImportFailureReason.ARTWORK_WRITE_FAILED: (
                    ImportResultCategory.COPY_FAILED
                ),
                ImportFailureReason.PATH_CONFLICT: (
                    ImportResultCategory.COPY_FAILED
                ),
                ImportFailureReason.DATABASE_FAILED: (
                    ImportResultCategory.DATABASE_FAILED
                ),
                ImportFailureReason.SOURCE_NOT_FOUND: (
                    ImportResultCategory.READ_FAILED
                ),
                ImportFailureReason.SOURCE_NOT_A_FILE: (
                    ImportResultCategory.READ_FAILED
                ),
                ImportFailureReason.SOURCE_CHANGED: (
                    ImportResultCategory.READ_FAILED
                ),
                ImportFailureReason.SOURCE_UNREADABLE: (
                    ImportResultCategory.READ_FAILED
                ),
                ImportFailureReason.INVALID_TEMPORARY_SONG: (
                    ImportResultCategory.READ_FAILED
                ),
                ImportFailureReason.FINGERPRINT_FAILED: (
                    ImportResultCategory.READ_FAILED
                ),
                ImportFailureReason.CANCELLED: ImportResultCategory.CANCELLED,
                ImportFailureReason.INTERNAL_ERROR: (
                    ImportResultCategory.CHECK_FAILED
                ),
            }.get(
                result.failure_reason,
                ImportResultCategory.CHECK_FAILED,
            )
            message = {
                ImportResultCategory.COPY_FAILED: "无法安全复制或保存托管文件。",
                ImportResultCategory.DATABASE_FAILED: "无法将歌曲写入曲库。",
                ImportResultCategory.READ_FAILED: "导入时无法重新验证源文件。",
                ImportResultCategory.CANCELLED: "此项目因用户取消而未导入。",
                ImportResultCategory.CHECK_FAILED: "导入时发生未预期错误。",
            }[category]
        return ImportResultEntry(preview.display_name, category, message)

    def _refresh_after_import(self) -> None:
        self._user_songs_model.refresh()
        self._unified_songs_model.refresh()
        self._library_summary.refresh()

    def _initialize_live_summary(self) -> None:
        duplicate_statuses = {
            ImportPreviewStatus.LIBRARY_DUPLICATE,
            ImportPreviewStatus.BATCH_DUPLICATE,
        }
        skipped_statuses = {
            ImportPreviewStatus.UNSUPPORTED_FORMAT,
        }
        failed_statuses = {
            ImportPreviewStatus.UNREADABLE,
            ImportPreviewStatus.METADATA_FAILED,
            ImportPreviewStatus.INVALID_PATH,
            ImportPreviewStatus.CHECK_FAILED,
            ImportPreviewStatus.WAITING,
            ImportPreviewStatus.CHECKING,
        }
        self._live_success_count = 0
        self._live_duplicate_count = sum(
            item.status in duplicate_statuses
            for item in self._preview_model.items
        )
        self._live_skipped_count = sum(
            item.status in skipped_statuses
            or (item.importable and not item.included)
            for item in self._preview_model.items
        )
        self._live_failed_count = sum(
            item.status in failed_statuses
            for item in self._preview_model.items
        )
        self.liveSummaryChanged.emit()

    def _start_worker(
        self,
        worker: QObject,
        cancel_event: threading.Event,
        task_kind: str,
    ) -> None:
        if self._thread is not None:
            raise RuntimeError("an import task is already active")
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)  # type: ignore[attr-defined]
        worker.finished.connect(  # type: ignore[attr-defined]
            thread.quit,
            Qt.ConnectionType.DirectConnection,
        )
        worker.finished.connect(worker.deleteLater)  # type: ignore[attr-defined]
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_thread_finished)
        self._thread = thread
        self._worker = worker
        self._cancel_event = cancel_event
        self._task_kind = task_kind
        self.activeTaskChanged.emit()
        self.canConfirmChanged.emit()
        thread.start()

    @Slot()
    def _on_thread_finished(self) -> None:
        self._thread = None
        self._worker = None
        self._cancel_event = None
        self._task_kind = ""
        self.activeTaskChanged.emit()
        self.canConfirmChanged.emit()
        if self._exit_after_task:
            self._exit_after_task = False
            self._authorize_exit()

    def _authorize_exit(self) -> None:
        if not self._exit_authorized:
            self._exit_authorized = True
            self.exitAuthorizedChanged.emit()
        self.exitReady.emit()

    def _initial_directory(self) -> Path:
        candidates: list[Path] = []
        if self._last_directory is not None:
            candidates.append(self._last_directory)
        try:
            candidates.extend(self._dialog_directories())
        except Exception:
            self._logger.exception("Import dialog directory lookup failed")
        for candidate in candidates:
            try:
                path = Path(candidate).expanduser()
                if path.is_absolute() and path.is_dir():
                    return path.resolve(strict=False)
            except (OSError, RuntimeError, TypeError, ValueError):
                continue
        return Path.home().resolve(strict=False)

    def _remember_selection(self, values: Sequence[str | Path]) -> None:
        if not values:
            return
        try:
            path = Path(values[-1]).expanduser().resolve(strict=False)
            candidate = path if path.is_dir() else path.parent
            if candidate.is_dir():
                self._last_directory = candidate
        except (OSError, RuntimeError, TypeError, ValueError):
            return

    def _reset_progress(self, *, stage: str = "", total: int = 0) -> None:
        self._current_stage = stage
        self._current_file = ""
        self._processed_count = 0
        self._total_count = total
        self._overall_progress = 0.0
        self.progressChanged.emit()

    def _set_progress(
        self,
        *,
        stage: str | None = None,
        current_file: str | None = None,
        processed: int | None = None,
        total: int | None = None,
        overall: float | None = None,
    ) -> None:
        if stage is not None:
            self._current_stage = stage
        if current_file is not None:
            self._current_file = current_file
        if processed is not None:
            self._processed_count = processed
        if total is not None:
            self._total_count = total
        if overall is not None:
            self._overall_progress = max(0.0, min(1.0, overall))
        self.progressChanged.emit()

    def _set_message(self, message: str) -> None:
        if message == self._last_message:
            return
        self._last_message = message
        self.messageChanged.emit()
