from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .audio import AudioInspectionFailureReason
from .song import TemporarySong


class ExternalInputOrigin(str, Enum):
    """Stable entry point that supplied one temporary-audio batch."""

    STARTUP_ARGUMENTS = "startup_arguments"
    IPC_ARGUMENTS = "ipc_arguments"
    SHELL_OPEN = "shell_open"
    IPC_OPEN_FILES = "ipc_open_files"
    DRAG_AND_DROP = "drag_and_drop"
    FILE_DIALOG = "file_dialog"
    FOLDER_DIALOG = "folder_dialog"


class ExternalInputRejectionReason(str, Enum):
    """Stable classification for one external path that was not accepted."""

    NOT_FOUND = "not_found"
    NOT_A_FILE_OR_DIRECTORY = "not_a_file_or_directory"
    UNSUPPORTED_EXTENSION = "unsupported_extension"
    DIRECTORY_NOT_FOUND = "directory_not_found"
    ACCESS_DENIED = "access_denied"
    INVALID_PATH = "invalid_path"
    DUPLICATE = "duplicate"
    EMPTY_DIRECTORY = "empty_directory"
    NO_SUPPORTED_FILES = "no_supported_files"
    NON_LOCAL_URL = "non_local_url"


@dataclass(frozen=True, slots=True)
class RejectedExternalInput:
    """Expected invalid input that does not abort the surrounding batch."""

    original_input: str
    normalized_path: Path | None
    reason: ExternalInputRejectionReason | AudioInspectionFailureReason
    message: str


@dataclass(frozen=True, slots=True)
class DuplicateExternalInput:
    """Valid audio input omitted because an earlier path resolved identically."""

    original_input: str
    normalized_path: Path
    identity: str
    first_original_input: str
    reason: ExternalInputRejectionReason
    message: str


@dataclass(frozen=True, slots=True)
class ExternalInputFailure:
    """Safe public description of an operational path-resolution failure."""

    original_input: str
    normalized_path: Path | None
    reason: ExternalInputRejectionReason | AudioInspectionFailureReason
    message: str


@dataclass(frozen=True, slots=True)
class ExternalInputResult:
    """Complete, item-granular result of resolving one external input batch."""

    songs: tuple[TemporarySong, ...] = ()
    rejected: tuple[RejectedExternalInput, ...] = ()
    duplicates: tuple[DuplicateExternalInput, ...] = ()
    errors: tuple[ExternalInputFailure, ...] = ()
