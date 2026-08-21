from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from native.domain.user_library import FileFingerprint

FILE_STREAM_CHUNK_SIZE: Final = 1024 * 1024
SHA256_ALGORITHM: Final = "sha256"

ByteProgressCallback = Callable[[int, int], None]
CancellationCallback = Callable[[], bool]


class FileTransferCancelled(Exception):
    """Cooperative cancellation observed between streaming file blocks."""


class FileFingerprintReadError(Exception):
    """A source file could not be fully read for exact fingerprinting."""


class ManagedCopyError(Exception):
    """A managed staging copy could not be completed and synchronized."""


@dataclass(frozen=True, slots=True)
class FileCopyResult:
    fingerprint: FileFingerprint
    bytes_written: int

    def __post_init__(self) -> None:
        if not isinstance(self.fingerprint, FileFingerprint):
            raise TypeError("fingerprint must be FileFingerprint")
        if type(self.bytes_written) is not int or self.bytes_written < 0:
            raise ValueError("bytes_written must be non-negative integer")


def _cancelled(callback: CancellationCallback | None) -> bool:
    if callback is None:
        return False
    try:
        return bool(callback())
    except Exception:
        return False


def _notify(
    callback: ByteProgressCallback | None,
    current_bytes: int,
    total_bytes: int,
) -> None:
    if callback is None:
        return
    try:
        callback(current_bytes, total_bytes)
    except Exception:
        return


def hash_file_sha256(
    file_path: Path,
    *,
    expected_size: int | None = None,
    progress_callback: ByteProgressCallback | None = None,
    is_cancelled: CancellationCallback | None = None,
) -> FileFingerprint:
    """Hash every file byte using bounded 1 MiB reads."""
    if not isinstance(file_path, Path):
        raise TypeError("file_path must be a Path")
    if expected_size is not None and (
        type(expected_size) is not int or expected_size < 0
    ):
        raise ValueError("expected_size must be non-negative integer or None")
    try:
        total_bytes = (
            file_path.stat().st_size
            if expected_size is None
            else expected_size
        )
        digest = hashlib.sha256()
        completed = 0
        with file_path.open("rb") as source:
            while True:
                if _cancelled(is_cancelled):
                    raise FileTransferCancelled
                block = source.read(FILE_STREAM_CHUNK_SIZE)
                if not block:
                    break
                digest.update(block)
                completed += len(block)
                _notify(progress_callback, completed, total_bytes)
        if completed != total_bytes:
            raise FileFingerprintReadError(
                "The source size changed while it was being hashed."
            )
        return FileFingerprint(SHA256_ALGORITHM, digest.hexdigest())
    except FileTransferCancelled:
        raise
    except FileFingerprintReadError:
        raise
    except (OSError, ValueError) as exc:
        raise FileFingerprintReadError(
            "The source file could not be fingerprinted."
        ) from exc


def copy_file_with_sha256(
    source_path: Path,
    staging_path: Path,
    *,
    expected_size: int,
    progress_callback: ByteProgressCallback | None = None,
    is_cancelled: CancellationCallback | None = None,
) -> FileCopyResult:
    """Copy once to a new staging file while hashing the same byte stream."""
    if not isinstance(source_path, Path):
        raise TypeError("source_path must be a Path")
    if not isinstance(staging_path, Path):
        raise TypeError("staging_path must be a Path")
    if type(expected_size) is not int or expected_size < 0:
        raise ValueError("expected_size must be a non-negative integer")

    digest = hashlib.sha256()
    completed = 0
    try:
        with source_path.open("rb") as source, staging_path.open(
            "xb"
        ) as destination:
            while True:
                if _cancelled(is_cancelled):
                    raise FileTransferCancelled
                block = source.read(FILE_STREAM_CHUNK_SIZE)
                if not block:
                    break
                destination.write(block)
                digest.update(block)
                completed += len(block)
                _notify(progress_callback, completed, expected_size)
            destination.flush()
            os.fsync(destination.fileno())
        if completed != expected_size:
            raise ManagedCopyError(
                "The managed copy byte count does not match the source."
            )
        if staging_path.stat().st_size != expected_size:
            raise ManagedCopyError(
                "The managed staging file has an unexpected size."
            )
        return FileCopyResult(
            fingerprint=FileFingerprint(
                SHA256_ALGORITHM,
                digest.hexdigest(),
            ),
            bytes_written=completed,
        )
    except FileTransferCancelled:
        raise
    except ManagedCopyError:
        raise
    except OSError as exc:
        raise ManagedCopyError(
            "The managed file could not be copied."
        ) from exc
