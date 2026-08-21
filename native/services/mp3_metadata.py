from __future__ import annotations

import logging
import math
import os
import stat
import time
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO, Final, Protocol, runtime_checkable

from mutagen import File as detect_audio_type
from mutagen import MutagenError
from mutagen.mp3 import HeaderNotFoundError, MP3

from native.domain.audio import (
    MAX_EMBEDDED_ARTWORK_BYTES,
    AudioInspectionFailureReason,
    AudioInspectionResult,
    AudioInspectionWarning,
    AudioMetadata,
    EmbeddedArtwork,
)

# Mutagen's ID3 reader materializes the complete tag. This separate bound lets
# an artwork just above the public 16 MiB limit be classified normally while
# preventing an attacker-controlled ID3 declaration from causing an unbounded
# allocation. Oversized tags are skipped and MPEG frames are still inspected.
MAX_ID3_TAG_BYTES: Final = MAX_EMBEDDED_ARTWORK_BYTES + (1024 * 1024)
_FRONT_COVER_TYPE: Final = 3
_JPEG_MAGIC: Final = b"\xff\xd8\xff"
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_MIME_ALIASES: Final = {
    "image/jpeg": "image/jpeg",
    "image/jpg": "image/jpeg",
    "image/png": "image/png",
}

_FAILURE_MESSAGES: Final = {
    AudioInspectionFailureReason.NOT_FOUND: "Audio file was not found.",
    AudioInspectionFailureReason.NOT_A_FILE: (
        "Audio path is not a regular file."
    ),
    AudioInspectionFailureReason.ACCESS_DENIED: (
        "Audio file could not be accessed."
    ),
    AudioInspectionFailureReason.INVALID_MP3: (
        "File does not contain a valid MP3 audio stream."
    ),
    AudioInspectionFailureReason.UNSUPPORTED_AUDIO: (
        "File contains an unsupported audio format."
    ),
    AudioInspectionFailureReason.METADATA_READ_FAILED: (
        "Audio metadata could not be read."
    ),
}

Mp3Parser = Callable[..., object]
AudioTypeDetector = Callable[..., object | None]


@runtime_checkable
class AudioMetadataReader(Protocol):
    def inspect(self, file_path: Path) -> AudioInspectionResult: ...


class _SkippedId3:
    def __init__(self, size: int) -> None:
        self.size = size


def _add_warning(
    warnings: list[AudioInspectionWarning],
    warning: AudioInspectionWarning,
) -> None:
    if warning not in warnings:
        warnings.append(warning)


def _text_values(tags: object | None, frame_name: str) -> tuple[str, ...]:
    if tags is None:
        return ()
    getall = getattr(tags, "getall", None)
    if not callable(getall):
        return ()
    values: list[str] = []
    for frame in getall(frame_name):
        for value in getattr(frame, "text", ()):
            if not isinstance(value, str):
                continue
            normalized = value.strip()
            if normalized:
                values.append(normalized)
    return tuple(values)


def _stable_unique(values: tuple[str, ...]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return tuple(result)


def _positive_integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        numeric = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(numeric) or numeric <= 0:
        return None
    return int(numeric)


def _picture_type(frame: object) -> int | None:
    value = getattr(frame, "type", None)
    if isinstance(value, bool):
        return None
    try:
        converted = int(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return converted if converted >= 0 else None


def _artwork_sort_key(
    indexed_frame: tuple[int, object],
) -> tuple[int, int, str, str, int]:
    index, frame = indexed_frame
    picture_type = _picture_type(frame)
    mime = str(getattr(frame, "mime", "") or "").strip().casefold()
    description = str(getattr(frame, "desc", "") or "")
    return (
        0 if picture_type == _FRONT_COVER_TYPE else 1,
        picture_type if picture_type is not None else 2**31 - 1,
        mime,
        description,
        index,
    )


def _has_valid_signature(mime_type: str, data: bytes) -> bool:
    if mime_type == "image/jpeg":
        return data.startswith(_JPEG_MAGIC)
    if mime_type == "image/png":
        return data.startswith(_PNG_SIGNATURE)
    return False


def _extract_artwork(
    tags: object | None,
    warnings: list[AudioInspectionWarning],
) -> EmbeddedArtwork | None:
    if tags is None:
        return None
    getall = getattr(tags, "getall", None)
    if not callable(getall):
        return None
    frames = tuple(getall("APIC"))
    for unused_index, frame in sorted(
        enumerate(frames),
        key=_artwork_sort_key,
    ):
        raw_mime = str(getattr(frame, "mime", "") or "").strip().casefold()
        mime_type = _MIME_ALIASES.get(raw_mime)
        if mime_type is None:
            _add_warning(
                warnings,
                AudioInspectionWarning.UNSUPPORTED_ARTWORK,
            )
            continue
        data = getattr(frame, "data", None)
        if not isinstance(data, (bytes, bytearray, memoryview)) or not data:
            _add_warning(warnings, AudioInspectionWarning.INVALID_ARTWORK)
            continue
        if len(data) > MAX_EMBEDDED_ARTWORK_BYTES:
            _add_warning(
                warnings,
                AudioInspectionWarning.ARTWORK_TOO_LARGE,
            )
            continue
        immutable_data = bytes(data)
        if not _has_valid_signature(mime_type, immutable_data):
            _add_warning(warnings, AudioInspectionWarning.INVALID_ARTWORK)
            continue
        description_value = getattr(frame, "desc", None)
        description = (
            description_value.strip()
            if isinstance(description_value, str)
            and description_value.strip()
            else None
        )
        return EmbeddedArtwork(
            mime_type=mime_type,
            data=immutable_data,
            picture_type=_picture_type(frame),
            description=description,
        )
    return None


def _id3_tag_size(header: bytes) -> int | None:
    if len(header) < 10 or header[:3] != b"ID3":
        return None
    encoded_size = header[6:10]
    if any(byte & 0x80 for byte in encoded_size):
        return None
    payload_size = (
        (encoded_size[0] << 21)
        | (encoded_size[1] << 14)
        | (encoded_size[2] << 7)
        | encoded_size[3]
    )
    return payload_size + 10


class Mp3MetadataReader:
    """Read-only Mutagen-backed MP3 validation and metadata mapping."""

    def __init__(
        self,
        *,
        parser: Mp3Parser = MP3,
        type_detector: AudioTypeDetector = detect_audio_type,
        logger: logging.Logger | None = None,
    ) -> None:
        if not callable(parser):
            raise TypeError("parser must be callable")
        if not callable(type_detector):
            raise TypeError("type_detector must be callable")
        self._parser = parser
        self._type_detector = type_detector
        self._logger = logger or logging.getLogger(__name__)

    def inspect(self, file_path: Path) -> AudioInspectionResult:
        if not isinstance(file_path, Path):
            raise TypeError("file_path must be a Path")
        if not file_path.is_absolute():
            raise ValueError("file_path must be absolute")
        try:
            normalized = file_path.resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError("file_path must be normalized") from exc
        if os.path.normcase(str(normalized)) != os.path.normcase(str(file_path)):
            raise ValueError("file_path must be normalized")

        started = time.perf_counter()
        try:
            try:
                status = file_path.stat()
            except FileNotFoundError:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.NOT_FOUND,
                    started=started,
                )
            except PermissionError as exc:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.ACCESS_DENIED,
                    started=started,
                    exception=exc,
                )
            except OSError as exc:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.METADATA_READ_FAILED,
                    started=started,
                    exception=exc,
                )
            if not stat.S_ISREG(status.st_mode):
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.NOT_A_FILE,
                    started=started,
                )

            try:
                with file_path.open("rb") as stream:
                    header = stream.read(10)
                    stream.seek(0)
                    tag_size = _id3_tag_size(header)
                    skipped_oversized_tag = (
                        tag_size is not None and tag_size > MAX_ID3_TAG_BYTES
                    )
                    parser_options: dict[str, object] = {}
                    if skipped_oversized_tag:
                        parser_options["ID3"] = (
                            lambda unused_stream, **unused_options: _SkippedId3(
                                tag_size
                            )
                        )
                    try:
                        audio = self._parser(stream, **parser_options)
                    except HeaderNotFoundError as exc:
                        reason = self._classify_header_failure(stream)
                        return self._finish_failure(
                            file_path,
                            reason,
                            started=started,
                            exception=exc,
                        )
            except FileNotFoundError:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.NOT_FOUND,
                    started=started,
                )
            except PermissionError as exc:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.ACCESS_DENIED,
                    started=started,
                    exception=exc,
                )
            except MutagenError as exc:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.INVALID_MP3,
                    started=started,
                    exception=exc,
                )
            except OSError as exc:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.METADATA_READ_FAILED,
                    started=started,
                    exception=exc,
                )
            except Exception as exc:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.METADATA_READ_FAILED,
                    started=started,
                    exception=exc,
                )

            warnings: list[AudioInspectionWarning] = []
            tags = None if skipped_oversized_tag else getattr(audio, "tags", None)
            if skipped_oversized_tag:
                _add_warning(
                    warnings,
                    AudioInspectionWarning.ARTWORK_TOO_LARGE,
                )

            title_values = _text_values(tags, "TIT2")
            if title_values:
                title = title_values[0]
            else:
                _add_warning(warnings, AudioInspectionWarning.MISSING_TITLE)
                title = (
                    file_path.stem.strip()
                    or file_path.name.strip()
                    or "Untitled"
                )

            artists = _stable_unique(_text_values(tags, "TPE1"))
            if not artists:
                _add_warning(warnings, AudioInspectionWarning.MISSING_ARTIST)

            album_values = _text_values(tags, "TALB")
            album = album_values[0] if album_values else None
            if album is None:
                _add_warning(warnings, AudioInspectionWarning.MISSING_ALBUM)

            info = getattr(audio, "info", None)
            duration_seconds = getattr(info, "length", None)
            if isinstance(duration_seconds, bool) or not isinstance(
                duration_seconds,
                (int, float),
            ):
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.INVALID_MP3,
                    started=started,
                )
            numeric_duration = float(duration_seconds)
            if not math.isfinite(numeric_duration) or numeric_duration <= 0:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.INVALID_MP3,
                    started=started,
                )
            duration_ms = round(numeric_duration * 1000)
            if duration_ms <= 0:
                return self._finish_failure(
                    file_path,
                    AudioInspectionFailureReason.INVALID_MP3,
                    started=started,
                )

            metadata = AudioMetadata(
                title=title,
                artists=artists,
                album=album,
                duration_ms=duration_ms,
                bitrate_bps=_positive_integer(getattr(info, "bitrate", None)),
                sample_rate_hz=_positive_integer(
                    getattr(info, "sample_rate", None)
                ),
                channels=_positive_integer(getattr(info, "channels", None)),
                embedded_artwork=_extract_artwork(tags, warnings),
            )
            result = AudioInspectionResult.success(
                metadata,
                warnings=tuple(warnings),
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            self._logger.debug(
                "MP3 inspection succeeded: file=%s elapsed_ms=%.3f warnings=%s",
                file_path.name,
                elapsed_ms,
                [warning.value for warning in result.warnings],
            )
            return result
        except Exception:
            # Domain construction and mapping bugs are still contained at the
            # file boundary so one candidate cannot terminate a user batch.
            self._logger.exception(
                "Unexpected MP3 inspection failure: file=%s",
                file_path.name,
            )
            return self._finish_failure(
                file_path,
                AudioInspectionFailureReason.METADATA_READ_FAILED,
                started=started,
            )

    def _classify_header_failure(
        self,
        stream: BinaryIO,
    ) -> AudioInspectionFailureReason:
        try:
            stream.seek(0)
            detected = self._type_detector(stream)
        except Exception:
            return AudioInspectionFailureReason.INVALID_MP3
        return (
            AudioInspectionFailureReason.UNSUPPORTED_AUDIO
            if detected is not None
            else AudioInspectionFailureReason.INVALID_MP3
        )

    def _finish_failure(
        self,
        file_path: Path,
        reason: AudioInspectionFailureReason,
        *,
        started: float,
        exception: BaseException | None = None,
    ) -> AudioInspectionResult:
        elapsed_ms = (time.perf_counter() - started) * 1000
        if exception is None:
            self._logger.debug(
                "MP3 inspection rejected: file=%s reason=%s elapsed_ms=%.3f",
                file_path.name,
                reason.value,
                elapsed_ms,
            )
        else:
            self._logger.error(
                "MP3 inspection failed: file=%s reason=%s elapsed_ms=%.3f",
                file_path.name,
                reason.value,
                elapsed_ms,
                exc_info=(
                    type(exception),
                    exception,
                    exception.__traceback__,
                ),
            )
        return AudioInspectionResult.failure(
            reason,
            message=_FAILURE_MESSAGES[reason],
        )
