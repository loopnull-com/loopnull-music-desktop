from __future__ import annotations

import hashlib
import logging
import ntpath
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Final

from native.core.errors import ExternalInputError
from native.domain.external_input import (
    DuplicateExternalInput,
    ExternalInputFailure,
    ExternalInputRejectionReason,
    ExternalInputResult,
    RejectedExternalInput,
)
from native.domain.media_identity import MediaSource, TrackRef
from native.domain.song import (
    SongAvailability,
    TemporarySong,
)

SUPPORTED_EXTERNAL_AUDIO_EXTENSIONS: Final = frozenset({".mp3"})

_LOGGER = logging.getLogger(__name__)
_INVALID_WINDOWS_CHARACTERS: Final = frozenset('<>"|?*')

_MESSAGES: Final = {
    ExternalInputRejectionReason.NOT_FOUND: "Path was not found.",
    ExternalInputRejectionReason.NOT_A_FILE_OR_DIRECTORY: (
        "Path is not a regular file or directory."
    ),
    ExternalInputRejectionReason.UNSUPPORTED_EXTENSION: (
        "File type is not supported."
    ),
    ExternalInputRejectionReason.DIRECTORY_NOT_FOUND: (
        "Directory was not found."
    ),
    ExternalInputRejectionReason.ACCESS_DENIED: "Path could not be accessed.",
    ExternalInputRejectionReason.INVALID_PATH: "Path is invalid.",
    ExternalInputRejectionReason.DUPLICATE: (
        "File duplicates an earlier input and was ignored."
    ),
    ExternalInputRejectionReason.EMPTY_DIRECTORY: "Directory is empty.",
    ExternalInputRejectionReason.NO_SUPPORTED_FILES: (
        "Directory contains no supported audio files."
    ),
}


@dataclass(slots=True)
class _ResolutionState:
    songs: list[TemporarySong] = field(default_factory=list)
    rejected: list[RejectedExternalInput] = field(default_factory=list)
    duplicates: list[DuplicateExternalInput] = field(default_factory=list)
    errors: list[ExternalInputFailure] = field(default_factory=list)
    first_by_identity: dict[str, str] = field(default_factory=dict)

    def result(self) -> ExternalInputResult:
        return ExternalInputResult(
            songs=tuple(self.songs),
            rejected=tuple(self.rejected),
            duplicates=tuple(self.duplicates),
            errors=tuple(self.errors),
        )


def _normalize_cwd(cwd: Path) -> Path:
    if not isinstance(cwd, Path):
        raise TypeError("cwd must be a Path")
    if not cwd.is_absolute():
        raise ExternalInputError("cwd must be an absolute path")
    try:
        return cwd.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ExternalInputError("cwd could not be normalized") from exc


def _validate_recursive(recursive: bool) -> None:
    if type(recursive) is not bool:
        raise TypeError("recursive must be a bool")


def _is_obviously_invalid_path(value: str) -> bool:
    if not value or "\x00" in value:
        return True
    if os.name != "nt":
        return False

    candidate = value
    if candidate.startswith("\\\\?\\"):
        candidate = candidate[4:]
        if candidate.upper().startswith("UNC\\"):
            candidate = "\\\\" + candidate[4:]
    if any(character in candidate for character in _INVALID_WINDOWS_CHARACTERS):
        return True

    drive, tail = ntpath.splitdrive(candidate)
    if ":" in tail:
        return True
    windows_path = PureWindowsPath(candidate)
    if windows_path.drive and not windows_path.is_absolute():
        return True
    if windows_path.is_reserved():
        return True
    return any(
        part not in {".", ".."} and part.rstrip(" .") != part
        for part in windows_path.parts
        if part != windows_path.anchor
    )


def _coerce_input_path(
    value: str | Path,
    *,
    cwd: Path,
    state: _ResolutionState,
) -> tuple[str, Path] | None:
    if isinstance(value, Path):
        original_input = str(value)
    elif isinstance(value, str):
        original_input = value
    else:
        original_input = repr(value)
        state.errors.append(
            ExternalInputFailure(
                original_input=original_input,
                normalized_path=None,
                reason=ExternalInputRejectionReason.INVALID_PATH,
                message=_MESSAGES[ExternalInputRejectionReason.INVALID_PATH],
            )
        )
        return None

    if _is_obviously_invalid_path(original_input):
        state.errors.append(
            ExternalInputFailure(
                original_input=original_input,
                normalized_path=None,
                reason=ExternalInputRejectionReason.INVALID_PATH,
                message=_MESSAGES[ExternalInputRejectionReason.INVALID_PATH],
            )
        )
        return None

    try:
        input_path = Path(original_input)
        candidate = input_path if input_path.is_absolute() else cwd / input_path
        normalized = candidate.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        _LOGGER.exception("External path normalization failed")
        state.errors.append(
            ExternalInputFailure(
                original_input=original_input,
                normalized_path=None,
                reason=ExternalInputRejectionReason.INVALID_PATH,
                message=_MESSAGES[ExternalInputRejectionReason.INVALID_PATH],
            )
        )
        return None
    return original_input, normalized


def _reject(
    state: _ResolutionState,
    *,
    original_input: str,
    normalized_path: Path | None,
    reason: ExternalInputRejectionReason,
) -> None:
    state.rejected.append(
        RejectedExternalInput(
            original_input=original_input,
            normalized_path=normalized_path,
            reason=reason,
            message=_MESSAGES[reason],
        )
    )


def _fail(
    state: _ResolutionState,
    *,
    original_input: str,
    normalized_path: Path | None,
    reason: ExternalInputRejectionReason,
    exception: BaseException,
) -> None:
    _LOGGER.error(
        "External path operation failed for name=%s",
        None if normalized_path is None else normalized_path.name,
        exc_info=exception,
    )
    state.errors.append(
        ExternalInputFailure(
            original_input=original_input,
            normalized_path=normalized_path,
            reason=reason,
            message=_MESSAGES[reason],
        )
    )


def _inspect_existing_path(
    candidate: Path,
    *,
    original_input: str,
    missing_reason: ExternalInputRejectionReason,
    state: _ResolutionState,
) -> tuple[Path, os.stat_result] | None:
    try:
        normalized = candidate.resolve(strict=True)
        status = normalized.stat()
    except FileNotFoundError:
        _reject(
            state,
            original_input=original_input,
            normalized_path=candidate,
            reason=missing_reason,
        )
        return None
    except PermissionError as exc:
        _fail(
            state,
            original_input=original_input,
            normalized_path=candidate,
            reason=ExternalInputRejectionReason.ACCESS_DENIED,
            exception=exc,
        )
        return None
    except (OSError, RuntimeError, ValueError) as exc:
        _fail(
            state,
            original_input=original_input,
            normalized_path=candidate,
            reason=ExternalInputRejectionReason.INVALID_PATH,
            exception=exc,
        )
        return None
    return normalized, status


def _path_identity_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def temporary_song_identity(path: Path) -> str:
    """Return the non-catalog identity derived from a normalized absolute path."""
    if not isinstance(path, Path):
        raise TypeError("path must be a Path")
    if not path.is_absolute():
        raise ExternalInputError("temporary identity requires an absolute path")
    digest = hashlib.sha256(
        _path_identity_key(path).encode("utf-8", errors="strict")
    ).hexdigest()
    return TrackRef.temporary(digest).canonical_key


def _add_file(
    candidate: Path,
    *,
    original_input: str,
    state: _ResolutionState,
) -> bool:
    inspected = _inspect_existing_path(
        candidate,
        original_input=original_input,
        missing_reason=ExternalInputRejectionReason.NOT_FOUND,
        state=state,
    )
    if inspected is None:
        return False
    normalized, status = inspected
    if not stat.S_ISREG(status.st_mode):
        _reject(
            state,
            original_input=original_input,
            normalized_path=normalized,
            reason=ExternalInputRejectionReason.NOT_A_FILE_OR_DIRECTORY,
        )
        return False
    if normalized.suffix.lower() not in SUPPORTED_EXTERNAL_AUDIO_EXTENSIONS:
        _reject(
            state,
            original_input=original_input,
            normalized_path=normalized,
            reason=ExternalInputRejectionReason.UNSUPPORTED_EXTENSION,
        )
        return False
    if not os.access(normalized, os.R_OK):
        state.errors.append(
            ExternalInputFailure(
                original_input=original_input,
                normalized_path=normalized,
                reason=ExternalInputRejectionReason.ACCESS_DENIED,
                message=_MESSAGES[ExternalInputRejectionReason.ACCESS_DENIED],
            )
        )
        return True

    identity = temporary_song_identity(normalized)
    first_original_input = state.first_by_identity.get(identity)
    if first_original_input is not None:
        state.duplicates.append(
            DuplicateExternalInput(
                original_input=original_input,
                normalized_path=normalized,
                identity=identity,
                first_original_input=first_original_input,
                reason=ExternalInputRejectionReason.DUPLICATE,
                message=_MESSAGES[ExternalInputRejectionReason.DUPLICATE],
            )
        )
        return True

    state.first_by_identity[identity] = original_input
    state.songs.append(
        TemporarySong(
            identity=identity,
            file_path=normalized,
            display_title=normalized.stem,
            source=MediaSource.TEMPORARY,
            availability=SongAvailability.AVAILABLE,
            original_input=original_input,
        )
    )
    return True


def _is_directory_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction()) if callable(is_junction) else False
    except OSError:
        return True


def _enumerate_directory(
    directory: Path,
    *,
    original_input: str,
    recursive: bool,
    state: _ResolutionState,
) -> tuple[tuple[Path, ...], int | None]:
    files: list[Path] = []
    directories: list[Path] = [directory]
    root_entry_count: int | None = None
    index = 0
    while index < len(directories):
        current = directories[index]
        index += 1
        try:
            with os.scandir(current) as iterator:
                entries = sorted(
                    iterator,
                    key=lambda entry: (entry.name.casefold(), entry.name),
                )
        except PermissionError as exc:
            _fail(
                state,
                original_input=original_input,
                normalized_path=current,
                reason=ExternalInputRejectionReason.ACCESS_DENIED,
                exception=exc,
            )
            continue
        except (OSError, RuntimeError, ValueError) as exc:
            _fail(
                state,
                original_input=original_input,
                normalized_path=current,
                reason=ExternalInputRejectionReason.INVALID_PATH,
                exception=exc,
            )
            continue

        if current == directory:
            root_entry_count = len(entries)
        for entry in entries:
            entry_path = Path(entry.path)
            try:
                if entry.is_file(follow_symlinks=True):
                    files.append(entry_path)
                    continue
                if (
                    recursive
                    and entry.is_dir(follow_symlinks=False)
                    and not _is_directory_link(entry_path)
                ):
                    directories.append(entry_path)
                    continue
                if entry.is_symlink():
                    continue
                if not entry.is_dir(follow_symlinks=False):
                    _reject(
                        state,
                        original_input=original_input,
                        normalized_path=entry_path.resolve(strict=False),
                        reason=(
                            ExternalInputRejectionReason.NOT_A_FILE_OR_DIRECTORY
                        ),
                    )
            except FileNotFoundError as exc:
                _fail(
                    state,
                    original_input=original_input,
                    normalized_path=entry_path,
                    reason=ExternalInputRejectionReason.INVALID_PATH,
                    exception=exc,
                )
            except PermissionError as exc:
                _fail(
                    state,
                    original_input=original_input,
                    normalized_path=entry_path,
                    reason=ExternalInputRejectionReason.ACCESS_DENIED,
                    exception=exc,
                )
            except (OSError, RuntimeError, ValueError) as exc:
                _fail(
                    state,
                    original_input=original_input,
                    normalized_path=entry_path,
                    reason=ExternalInputRejectionReason.INVALID_PATH,
                    exception=exc,
                )

    files.sort(
        key=lambda path: (
            str(path.relative_to(directory)).casefold(),
            str(path.relative_to(directory)),
        )
    )
    return tuple(files), root_entry_count


def _add_directory(
    candidate: Path,
    *,
    original_input: str,
    recursive: bool,
    state: _ResolutionState,
    missing_reason: ExternalInputRejectionReason,
) -> None:
    inspected = _inspect_existing_path(
        candidate,
        original_input=original_input,
        missing_reason=missing_reason,
        state=state,
    )
    if inspected is None:
        return
    normalized, status = inspected
    if not stat.S_ISDIR(status.st_mode):
        _reject(
            state,
            original_input=original_input,
            normalized_path=normalized,
            reason=ExternalInputRejectionReason.NOT_A_FILE_OR_DIRECTORY,
        )
        return

    errors_before_enumeration = len(state.errors)
    files, root_entry_count = _enumerate_directory(
        normalized,
        original_input=original_input,
        recursive=recursive,
        state=state,
    )
    if root_entry_count is None:
        return
    if root_entry_count == 0:
        _reject(
            state,
            original_input=original_input,
            normalized_path=normalized,
            reason=ExternalInputRejectionReason.EMPTY_DIRECTORY,
        )
        return

    supported_candidates = 0
    for path in files:
        if _add_file(path, original_input=original_input, state=state):
            supported_candidates += 1
    if (
        supported_candidates == 0
        and len(state.errors) == errors_before_enumeration
    ):
        _reject(
            state,
            original_input=original_input,
            normalized_path=normalized,
            reason=ExternalInputRejectionReason.NO_SUPPORTED_FILES,
        )


def resolve_external_file(
    file_path: str | Path,
    *,
    cwd: Path,
) -> ExternalInputResult:
    """Resolve exactly one file path without treating a directory as input."""
    normalized_cwd = _normalize_cwd(cwd)
    state = _ResolutionState()
    coerced = _coerce_input_path(file_path, cwd=normalized_cwd, state=state)
    if coerced is not None:
        original_input, candidate = coerced
        _add_file(candidate, original_input=original_input, state=state)
    return state.result()


def resolve_external_directory(
    directory_path: str | Path,
    *,
    cwd: Path,
    recursive: bool = False,
) -> ExternalInputResult:
    """Resolve one directory with stable ordering and optional safe recursion."""
    _validate_recursive(recursive)
    normalized_cwd = _normalize_cwd(cwd)
    state = _ResolutionState()
    coerced = _coerce_input_path(
        directory_path,
        cwd=normalized_cwd,
        state=state,
    )
    if coerced is not None:
        original_input, candidate = coerced
        _add_directory(
            candidate,
            original_input=original_input,
            recursive=recursive,
            state=state,
            missing_reason=ExternalInputRejectionReason.DIRECTORY_NOT_FOUND,
        )
    return state.result()


def resolve_inputs(
    inputs: Sequence[str | Path],
    *,
    cwd: Path,
    recursive: bool = False,
) -> ExternalInputResult:
    """Resolve mixed file/directory paths while preserving first-seen order."""
    if isinstance(inputs, (str, Path)) or not isinstance(inputs, Sequence):
        raise TypeError("inputs must be a sequence of strings or Paths")
    _validate_recursive(recursive)
    normalized_cwd = _normalize_cwd(cwd)
    state = _ResolutionState()
    for value in inputs:
        coerced = _coerce_input_path(value, cwd=normalized_cwd, state=state)
        if coerced is None:
            continue
        original_input, candidate = coerced
        inspected = _inspect_existing_path(
            candidate,
            original_input=original_input,
            missing_reason=ExternalInputRejectionReason.NOT_FOUND,
            state=state,
        )
        if inspected is None:
            continue
        normalized, status = inspected
        if stat.S_ISREG(status.st_mode):
            _add_file(
                normalized,
                original_input=original_input,
                state=state,
            )
        elif stat.S_ISDIR(status.st_mode):
            _add_directory(
                normalized,
                original_input=original_input,
                recursive=recursive,
                state=state,
                missing_reason=ExternalInputRejectionReason.NOT_FOUND,
            )
        else:
            _reject(
                state,
                original_input=original_input,
                normalized_path=normalized,
                reason=ExternalInputRejectionReason.NOT_A_FILE_OR_DIRECTORY,
            )
    return state.result()


def resolve_external_files(
    inputs: Sequence[str | Path],
    *,
    cwd: Path,
) -> ExternalInputResult:
    """Resolve an ordered file-only batch for explicit shell-open intent."""

    if isinstance(inputs, (str, Path)) or not isinstance(inputs, Sequence):
        raise TypeError("inputs must be a sequence of strings or Paths")
    normalized_cwd = _normalize_cwd(cwd)
    state = _ResolutionState()
    for value in inputs:
        coerced = _coerce_input_path(value, cwd=normalized_cwd, state=state)
        if coerced is None:
            continue
        original_input, candidate = coerced
        _add_file(candidate, original_input=original_input, state=state)
    return state.result()


def parse_positional_file_arguments(
    arguments: Sequence[str],
    *,
    cwd: Path,
) -> ExternalInputResult:
    """Resolve already-parsed CLI positionals without reading process state."""
    if isinstance(arguments, str) or not isinstance(arguments, Sequence):
        raise TypeError("arguments must be a sequence of strings")
    return resolve_inputs(arguments, cwd=cwd, recursive=False)
