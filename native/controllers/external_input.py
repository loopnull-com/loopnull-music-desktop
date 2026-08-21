from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Final, Protocol

from PySide6.QtCore import (
    QObject,
    Property,
    QStandardPaths,
    QUrl,
    Signal,
    Slot,
)

from native.core.ipc_protocol import (
    ACTIVATE_COMMAND,
    PROTOCOL_VERSION,
    ActivationRequest,
)
from native.domain.audio import (
    AudioInspectionFailureReason,
    AudioInspectionResult,
)
from native.domain.external_input import (
    DuplicateExternalInput,
    ExternalInputFailure,
    ExternalInputOrigin,
    ExternalInputRejectionReason,
    ExternalInputResult,
    RejectedExternalInput,
)
from native.models.temporary_song_list_model import TemporarySongListModel
from native.services.external_audio import (
    resolve_external_files,
    parse_positional_file_arguments,
    resolve_external_directory,
    resolve_inputs,
)
from native.services.mp3_metadata import AudioMetadataReader
from native.services.temporary_song_session import (
    SessionMergeResult,
    TemporarySongSession,
)

FILE_DIALOG_FILTER: Final = "MP3 Audio (*.mp3);;All Files (*)"
_UNEXPECTED_INPUT_MESSAGE: Final = (
    "External audio input could not be processed."
)
_NON_LOCAL_URL_MESSAGE: Final = "Only local file URLs are supported."
_INVALID_DROPPED_URL_MESSAGE: Final = "Dropped URL is invalid."
_CROSS_BATCH_DUPLICATE_MESSAGE: Final = (
    "File duplicates an earlier session input and was ignored."
)
_INSPECTION_FAILURE_MESSAGE: Final = "Audio metadata could not be read."
_REJECTED_INSPECTION_REASONS: Final = frozenset(
    {
        AudioInspectionFailureReason.NOT_FOUND,
        AudioInspectionFailureReason.NOT_A_FILE,
        AudioInspectionFailureReason.INVALID_MP3,
        AudioInspectionFailureReason.UNSUPPORTED_AUDIO,
    }
)

Resolver = Callable[..., ExternalInputResult]
DirectoryCandidates = Callable[[], Sequence[Path]]


class FileDialogAdapter(Protocol):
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


class NativeFileDialogAdapter:
    """Thin, injectable adapter over the native Windows file dialogs."""

    def select_files(
        self,
        *,
        initial_directory: Path,
    ) -> Sequence[str | Path]:
        from PySide6.QtWidgets import QFileDialog

        selected, unused_filter = QFileDialog.getOpenFileNames(
            None,
            "Open temporary audio files",
            str(initial_directory),
            FILE_DIALOG_FILTER,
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
            "Open temporary audio folder",
            str(initial_directory),
            QFileDialog.Option.ShowDirsOnly,
        )
        return selected or None


def _default_dialog_directories() -> tuple[Path, ...]:
    candidates: list[Path] = []
    music_location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.MusicLocation
    )
    if music_location:
        candidates.append(Path(music_location))
    home_location = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.HomeLocation
    )
    candidates.append(Path(home_location) if home_location else Path.home())
    return tuple(candidates)


class ExternalInputController(QObject):
    """Unifies native temporary-audio entry points into one session/model."""

    temporarySongCountChanged = Signal()
    lastAcceptedCountChanged = Signal()
    lastRejectedCountChanged = Signal()
    lastDuplicateCountChanged = Signal()
    lastErrorCountChanged = Signal()
    lastMessageChanged = Signal()
    lastOriginChanged = Signal()
    hasInputIssuesChanged = Signal()

    inputBatchProcessed = Signal(str, int, int, int, int)
    temporarySongsAdded = Signal(int)

    def __init__(
        self,
        session: TemporarySongSession,
        model: TemporarySongListModel,
        *,
        invocation_working_directory: Path,
        metadata_reader: AudioMetadataReader,
        dialog_adapter: FileDialogAdapter | None = None,
        dialog_directories: DirectoryCandidates | None = None,
        input_resolver: Resolver = resolve_inputs,
        directory_resolver: Resolver = resolve_external_directory,
        positional_resolver: Resolver = parse_positional_file_arguments,
        shell_file_resolver: Resolver = resolve_external_files,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
    ) -> None:
        if not isinstance(session, TemporarySongSession):
            raise TypeError("session must be a TemporarySongSession")
        if not isinstance(model, TemporarySongListModel):
            raise TypeError("model must be a TemporarySongListModel")
        if not isinstance(invocation_working_directory, Path):
            raise TypeError("invocation_working_directory must be a Path")
        if not invocation_working_directory.is_absolute():
            raise ValueError("invocation_working_directory must be absolute")
        if not isinstance(metadata_reader, AudioMetadataReader):
            raise TypeError("metadata_reader must implement AudioMetadataReader")

        super().__init__(parent)
        self._session = session
        self._model = model
        self._invocation_working_directory = (
            invocation_working_directory.resolve(strict=False)
        )
        self._metadata_reader = metadata_reader
        self._dialog_adapter = dialog_adapter or NativeFileDialogAdapter()
        self._dialog_directories = (
            dialog_directories or _default_dialog_directories
        )
        self._input_resolver = input_resolver
        self._directory_resolver = directory_resolver
        self._positional_resolver = positional_resolver
        self._shell_file_resolver = shell_file_resolver
        self._logger = logger or logging.getLogger(__name__)
        self._last_successful_directory: Path | None = None

        self._last_accepted_count = 0
        self._last_rejected_count = 0
        self._last_duplicate_count = 0
        self._last_error_count = 0
        self._last_message = ""
        self._last_origin = ""

    @property
    def metadata_reader(self) -> AudioMetadataReader:
        return self._metadata_reader

    def get_temporary_song_count(self) -> int:
        return self._session.count()

    temporarySongCount = Property(
        int,
        get_temporary_song_count,
        notify=temporarySongCountChanged,
        final=True,
    )

    def get_last_accepted_count(self) -> int:
        return self._last_accepted_count

    lastAcceptedCount = Property(
        int,
        get_last_accepted_count,
        notify=lastAcceptedCountChanged,
        final=True,
    )

    def get_last_rejected_count(self) -> int:
        return self._last_rejected_count

    lastRejectedCount = Property(
        int,
        get_last_rejected_count,
        notify=lastRejectedCountChanged,
        final=True,
    )

    def get_last_duplicate_count(self) -> int:
        return self._last_duplicate_count

    lastDuplicateCount = Property(
        int,
        get_last_duplicate_count,
        notify=lastDuplicateCountChanged,
        final=True,
    )

    def get_last_error_count(self) -> int:
        return self._last_error_count

    lastErrorCount = Property(
        int,
        get_last_error_count,
        notify=lastErrorCountChanged,
        final=True,
    )

    def get_last_message(self) -> str:
        return self._last_message

    lastMessage = Property(
        str,
        get_last_message,
        notify=lastMessageChanged,
        final=True,
    )

    def get_last_origin(self) -> str:
        return self._last_origin

    lastOrigin = Property(
        str,
        get_last_origin,
        notify=lastOriginChanged,
        final=True,
    )

    def get_has_input_issues(self) -> bool:
        return bool(
            self._last_rejected_count
            or self._last_duplicate_count
            or self._last_error_count
        )

    hasInputIssues = Property(
        bool,
        get_has_input_issues,
        notify=hasInputIssuesChanged,
        final=True,
    )

    def process_startup_arguments(
        self,
        arguments: Sequence[str],
        *,
        working_directory: str | Path,
    ) -> None:
        if not arguments:
            return
        self._process_with_resolver(
            origin=ExternalInputOrigin.STARTUP_ARGUMENTS,
            input_count=len(arguments),
            resolver=self._positional_resolver,
            inputs=arguments,
            working_directory=working_directory,
        )

    def process_ipc_request(self, request: ActivationRequest) -> None:
        if not isinstance(request, ActivationRequest):
            self._record_controller_failure(
                ExternalInputOrigin.IPC_ARGUMENTS,
                input_count=1,
            )
            return
        if not request.arguments:
            return
        if (
            request.protocol_version != PROTOCOL_VERSION
            or request.command != ACTIVATE_COMMAND
        ):
            self._logger.error("Invalid activation request reached controller")
            self._record_controller_failure(
                ExternalInputOrigin.IPC_ARGUMENTS,
                input_count=len(request.arguments),
            )
            return
        self._process_with_resolver(
            origin=ExternalInputOrigin.IPC_ARGUMENTS,
            input_count=len(request.arguments),
            resolver=self._positional_resolver,
            inputs=request.arguments,
            working_directory=request.working_directory,
        )

    def process_explicit_open_files(
        self,
        paths: Sequence[str | Path],
        *,
        working_directory: str | Path,
        origin: ExternalInputOrigin,
    ) -> tuple[str, ...]:
        if not paths:
            return ()
        if origin not in {
            ExternalInputOrigin.SHELL_OPEN,
            ExternalInputOrigin.IPC_OPEN_FILES,
        }:
            raise ValueError("origin must represent explicit file-open intent")
        return self._process_with_resolver(
            origin=origin,
            input_count=len(paths),
            resolver=self._shell_file_resolver,
            inputs=paths,
            working_directory=working_directory,
        )

    def process_local_paths(
        self,
        paths: Sequence[str | Path],
        *,
        working_directory: str | Path,
        source: ExternalInputOrigin,
    ) -> None:
        if not paths:
            return
        if not isinstance(source, ExternalInputOrigin):
            raise TypeError("source must be an ExternalInputOrigin")
        self._process_with_resolver(
            origin=source,
            input_count=len(paths),
            resolver=self._input_resolver,
            inputs=paths,
            working_directory=working_directory,
        )

    def process_dropped_urls(self, urls: Sequence[QUrl]) -> bool:
        if not urls:
            return False

        local_paths: list[str] = []
        rejected: list[RejectedExternalInput] = []
        for url in urls:
            if not isinstance(url, QUrl):
                rejected.append(
                    RejectedExternalInput(
                        original_input=type(url).__name__,
                        normalized_path=None,
                        reason=ExternalInputRejectionReason.NON_LOCAL_URL,
                        message=_INVALID_DROPPED_URL_MESSAGE,
                    )
                )
                continue
            if not url.isLocalFile():
                rejected.append(
                    RejectedExternalInput(
                        original_input=url.toString(),
                        normalized_path=None,
                        reason=ExternalInputRejectionReason.NON_LOCAL_URL,
                        message=_NON_LOCAL_URL_MESSAGE,
                    )
                )
                continue
            local_path = url.toLocalFile()
            if not local_path:
                rejected.append(
                    RejectedExternalInput(
                        original_input=url.toString(),
                        normalized_path=None,
                        reason=ExternalInputRejectionReason.NON_LOCAL_URL,
                        message=_INVALID_DROPPED_URL_MESSAGE,
                    )
                )
                continue
            local_paths.append(local_path)

        self._logger.info(
            "External input batch started: origin=%s inputs=%s",
            ExternalInputOrigin.DRAG_AND_DROP.value,
            len(urls),
        )
        self._logger.debug("Dropped local paths: %r", local_paths)
        try:
            local_result = (
                ExternalInputResult()
                if not local_paths
                else self._input_resolver(
                    local_paths,
                    cwd=self._invocation_working_directory,
                    recursive=False,
                )
            )
            result = ExternalInputResult(
                songs=local_result.songs,
                rejected=tuple(rejected) + local_result.rejected,
                duplicates=local_result.duplicates,
                errors=local_result.errors,
            )
            self._merge_batch(
                ExternalInputOrigin.DRAG_AND_DROP,
                result,
                input_count=len(urls),
            )
        except Exception:
            self._logger.exception("Dropped external audio batch failed")
            self._record_controller_failure(
                ExternalInputOrigin.DRAG_AND_DROP,
                input_count=len(urls),
            )
        return bool(local_paths)

    @Slot("QVariantList", result=bool)
    def processDroppedUrls(self, urls: object) -> bool:
        try:
            return self.process_dropped_urls(tuple(urls))  # type: ignore[arg-type]
        except TypeError:
            self._logger.exception("QML supplied an invalid dropped URL list")
            self._record_controller_failure(
                ExternalInputOrigin.DRAG_AND_DROP,
                input_count=1,
            )
            return False

    def open_files_dialog(self) -> None:
        initial_directory = self._initial_dialog_directory()
        try:
            selected = tuple(
                self._dialog_adapter.select_files(
                    initial_directory=initial_directory
                )
            )
        except Exception:
            self._logger.exception("Native file dialog failed")
            self._record_controller_failure(
                ExternalInputOrigin.FILE_DIALOG,
                input_count=1,
            )
            return
        if not selected:
            return
        self.process_local_paths(
            selected,
            working_directory=initial_directory,
            source=ExternalInputOrigin.FILE_DIALOG,
        )

    @Slot()
    def openFilesDialog(self) -> None:
        self.open_files_dialog()

    def open_folder_dialog(self) -> None:
        initial_directory = self._initial_dialog_directory()
        try:
            selected = self._dialog_adapter.select_folder(
                initial_directory=initial_directory
            )
        except Exception:
            self._logger.exception("Native folder dialog failed")
            self._record_controller_failure(
                ExternalInputOrigin.FOLDER_DIALOG,
                input_count=1,
            )
            return
        if selected is None or str(selected) == "":
            return
        self._process_with_resolver(
            origin=ExternalInputOrigin.FOLDER_DIALOG,
            input_count=1,
            resolver=self._directory_resolver,
            inputs=selected,
            working_directory=initial_directory,
        )

    @Slot()
    def openFolderDialog(self) -> None:
        self.open_folder_dialog()

    def _process_with_resolver(
        self,
        *,
        origin: ExternalInputOrigin,
        input_count: int,
        resolver: Resolver,
        inputs: object,
        working_directory: str | Path,
    ) -> tuple[str, ...]:
        self._logger.info(
            "External input batch started: origin=%s inputs=%s",
            origin.value,
            input_count,
        )
        self._logger.debug(
            "External input details: origin=%s inputs=%r cwd=%r",
            origin.value,
            inputs,
            working_directory,
        )
        try:
            cwd = self._absolute_working_directory(working_directory)
            if origin is ExternalInputOrigin.FOLDER_DIALOG:
                result = resolver(inputs, cwd=cwd, recursive=False)
            elif origin in {
                ExternalInputOrigin.STARTUP_ARGUMENTS,
                ExternalInputOrigin.IPC_ARGUMENTS,
                ExternalInputOrigin.SHELL_OPEN,
                ExternalInputOrigin.IPC_OPEN_FILES,
            }:
                result = resolver(inputs, cwd=cwd)
            else:
                result = resolver(inputs, cwd=cwd, recursive=False)
            return self._merge_batch(origin, result, input_count=input_count)
        except Exception:
            self._logger.exception(
                "External input batch failed: origin=%s",
                origin.value,
            )
            self._record_controller_failure(origin, input_count=input_count)
            return ()

    @staticmethod
    def _absolute_working_directory(value: str | Path) -> Path:
        if not isinstance(value, (str, Path)):
            raise TypeError("working_directory must be a string or Path")
        directory = Path(value).expanduser()
        if not directory.is_absolute():
            raise ValueError("working_directory must be absolute")
        return directory.resolve(strict=False)

    def _merge_batch(
        self,
        origin: ExternalInputOrigin,
        result: ExternalInputResult,
        *,
        input_count: int,
    ) -> tuple[str, ...]:
        if not isinstance(result, ExternalInputResult):
            raise TypeError("resolver must return ExternalInputResult")
        started = time.perf_counter()
        inspected_result, warning_count = self._inspect_candidates(result)
        merge = self._session.add_result(inspected_result)
        appended = self._model.append_songs(merge.added)
        if appended != merge.added:
            raise RuntimeError("temporary session and model became inconsistent")
        self._remember_successful_directory(inspected_result)
        self._update_batch_state(origin, merge)
        elapsed_ms = (time.perf_counter() - started) * 1000
        self._logger.info(
            "External input batch completed: origin=%s inputs=%s "
            "candidates=%s accepted=%s rejected=%s duplicates=%s errors=%s "
            "warnings=%s elapsed_ms=%.3f",
            origin.value,
            input_count,
            len(result.songs),
            len(merge.added),
            len(merge.rejected),
            len(merge.duplicates),
            len(merge.errors),
            warning_count,
            elapsed_ms,
        )
        valid_identities = {
            song.identity for song in merge.added
        } | {
            duplicate.identity for duplicate in merge.duplicates
        }
        ordered: list[str] = []
        seen: set[str] = set()
        for song in result.songs:
            if song.identity in valid_identities and song.identity not in seen:
                ordered.append(song.identity)
                seen.add(song.identity)
        return tuple(ordered)

    def _inspect_candidates(
        self,
        result: ExternalInputResult,
    ) -> tuple[ExternalInputResult, int]:
        songs = []
        rejected = list(result.rejected)
        duplicates = list(result.duplicates)
        errors = list(result.errors)
        warning_count = 0

        for song in result.songs:
            existing = self._session.get(song.identity)
            if existing is not None:
                duplicates.append(
                    DuplicateExternalInput(
                        original_input=song.original_input,
                        normalized_path=song.file_path,
                        identity=song.identity,
                        first_original_input=existing.original_input,
                        reason=ExternalInputRejectionReason.DUPLICATE,
                        message=_CROSS_BATCH_DUPLICATE_MESSAGE,
                    )
                )
                continue

            try:
                inspection = self._metadata_reader.inspect(song.file_path)
            except Exception:
                self._logger.exception(
                    "Injected metadata reader failed: file=%s",
                    song.file_path.name,
                )
                inspection = AudioInspectionResult.failure(
                    AudioInspectionFailureReason.METADATA_READ_FAILED,
                    message=_INSPECTION_FAILURE_MESSAGE,
                )
            if not isinstance(inspection, AudioInspectionResult):
                self._logger.error(
                    "Metadata reader returned an invalid result: file=%s",
                    song.file_path.name,
                )
                inspection = AudioInspectionResult.failure(
                    AudioInspectionFailureReason.METADATA_READ_FAILED,
                    message=_INSPECTION_FAILURE_MESSAGE,
                )

            if inspection.metadata is None:
                reason = inspection.failure_reason
                if reason is None:
                    raise RuntimeError(
                        "failed inspection result has no failure reason"
                    )
                if reason in _REJECTED_INSPECTION_REASONS:
                    rejected.append(
                        RejectedExternalInput(
                            original_input=song.original_input,
                            normalized_path=song.file_path,
                            reason=reason,
                            message=inspection.message,
                        )
                    )
                else:
                    errors.append(
                        ExternalInputFailure(
                            original_input=song.original_input,
                            normalized_path=song.file_path,
                            reason=reason,
                            message=inspection.message,
                        )
                    )
                continue

            warning_count += len(inspection.warnings)
            if inspection.warnings:
                self._logger.debug(
                    "MP3 inspection warnings: file=%s warnings=%s",
                    song.file_path.name,
                    [warning.value for warning in inspection.warnings],
                )
            songs.append(
                replace(
                    song,
                    display_title=inspection.metadata.title,
                    metadata=inspection.metadata,
                    inspection_warnings=inspection.warnings,
                )
            )

        return (
            ExternalInputResult(
                songs=tuple(songs),
                rejected=tuple(rejected),
                duplicates=tuple(duplicates),
                errors=tuple(errors),
            ),
            warning_count,
        )

    def _record_controller_failure(
        self,
        origin: ExternalInputOrigin,
        *,
        input_count: int,
    ) -> None:
        result = ExternalInputResult(
            errors=(
                ExternalInputFailure(
                    original_input="",
                    normalized_path=None,
                    reason=ExternalInputRejectionReason.INVALID_PATH,
                    message=_UNEXPECTED_INPUT_MESSAGE,
                ),
            )
        )
        self._merge_batch(origin, result, input_count=input_count)

    def _remember_successful_directory(
        self,
        result: ExternalInputResult,
    ) -> None:
        path: Path | None = None
        if result.songs:
            path = result.songs[-1].file_path
        elif result.duplicates:
            path = result.duplicates[-1].normalized_path
        if path is None:
            return
        candidate = path.parent
        try:
            if candidate.is_dir():
                self._last_successful_directory = candidate
        except OSError:
            return

    def _initial_dialog_directory(self) -> Path:
        candidates: list[Path] = []
        if self._last_successful_directory is not None:
            candidates.append(self._last_successful_directory)
        try:
            candidates.extend(self._dialog_directories())
        except Exception:
            self._logger.exception("Dialog directory fallback lookup failed")
        for candidate in candidates:
            try:
                path = Path(candidate).expanduser()
                if path.is_absolute() and path.is_dir():
                    return path.resolve(strict=False)
            except (OSError, RuntimeError, ValueError, TypeError):
                continue
        return Path.home().resolve(strict=False)

    def _update_batch_state(
        self,
        origin: ExternalInputOrigin,
        merge: SessionMergeResult,
    ) -> None:
        old_state = (
            self._session.count() - len(merge.added),
            self._last_accepted_count,
            self._last_rejected_count,
            self._last_duplicate_count,
            self._last_error_count,
            self._last_message,
            self._last_origin,
            self.get_has_input_issues(),
        )
        self._last_accepted_count = len(merge.added)
        self._last_rejected_count = len(merge.rejected)
        self._last_duplicate_count = len(merge.duplicates)
        self._last_error_count = len(merge.errors)
        self._last_origin = origin.value
        self._last_message = self._batch_message(merge)
        new_state = (
            self._session.count(),
            self._last_accepted_count,
            self._last_rejected_count,
            self._last_duplicate_count,
            self._last_error_count,
            self._last_message,
            self._last_origin,
            self.get_has_input_issues(),
        )
        signals = (
            self.temporarySongCountChanged,
            self.lastAcceptedCountChanged,
            self.lastRejectedCountChanged,
            self.lastDuplicateCountChanged,
            self.lastErrorCountChanged,
            self.lastMessageChanged,
            self.lastOriginChanged,
            self.hasInputIssuesChanged,
        )
        for old_value, new_value, signal in zip(
            old_state,
            new_state,
            signals,
            strict=True,
        ):
            if old_value != new_value:
                signal.emit()
        if merge.added:
            self.temporarySongsAdded.emit(len(merge.added))
        self.inputBatchProcessed.emit(
            origin.value,
            len(merge.added),
            len(merge.rejected),
            len(merge.duplicates),
            len(merge.errors),
        )

    @staticmethod
    def _batch_message(merge: SessionMergeResult) -> str:
        added = len(merge.added)
        rejected = len(merge.rejected)
        duplicates = len(merge.duplicates)
        errors = len(merge.errors)
        if not (rejected or duplicates or errors):
            return (
                f"Added {added} temporary song."
                if added == 1
                else f"Added {added} temporary songs."
            )
        return (
            f"Added {added}; rejected {rejected}; "
            f"duplicates {duplicates}; errors {errors}."
        )
