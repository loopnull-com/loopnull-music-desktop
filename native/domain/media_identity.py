from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePosixPath, PureWindowsPath


class MediaSource(str, Enum):
    """Stable business source for media identities."""

    USER = "user"
    TEMPORARY = "temporary"


def _validate_local_id(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("local_id must be a string")
    if not value or value != value.strip():
        raise ValueError("local_id must be non-empty and trimmed")
    if any(unicodedata.category(character) == "Cc" for character in value):
        raise ValueError("local_id must not contain control characters")
    if "/" in value or "\\" in value or value in {".", ".."}:
        raise ValueError("local_id must not contain path information")

    windows_path = PureWindowsPath(value)
    posix_path = PurePosixPath(value)
    if (
        windows_path.drive
        or windows_path.root
        or windows_path.is_absolute()
        or posix_path.is_absolute()
    ):
        raise ValueError("local_id must not be an absolute path")
    return value


@dataclass(frozen=True, slots=True)
class TrackRef:
    """Repository-independent media identity without availability semantics."""

    source: MediaSource
    local_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.source, MediaSource):
            raise TypeError("source must be MediaSource")
        object.__setattr__(self, "local_id", _validate_local_id(self.local_id))

    @property
    def canonical_key(self) -> str:
        return f"{self.source.value}:{self.local_id}"

    @property
    def is_persistent(self) -> bool:
        return self.source is not MediaSource.TEMPORARY

    @property
    def is_session_scoped(self) -> bool:
        return self.source is MediaSource.TEMPORARY

    def __str__(self) -> str:
        return self.canonical_key

    @classmethod
    def parse(cls, value: str) -> TrackRef:
        if not isinstance(value, str):
            raise TypeError("canonical key must be a string")
        if not value or value != value.strip():
            raise ValueError("canonical key must be non-empty and trimmed")

        source_value, separator, local_id = value.partition(":")
        if not separator:
            raise ValueError("canonical key must contain a source separator")
        if not source_value:
            raise ValueError("canonical key source must be non-empty")
        try:
            source = MediaSource(source_value)
        except ValueError as exc:
            raise ValueError("canonical key has an unknown media source") from exc
        return cls(source=source, local_id=local_id)

    @classmethod
    def user(cls, public_id: str) -> TrackRef:
        return cls(MediaSource.USER, public_id)

    @classmethod
    def temporary(cls, local_id: str) -> TrackRef:
        if isinstance(local_id, str) and local_id.startswith(
            f"{MediaSource.TEMPORARY.value}:"
        ):
            raise ValueError(
                "temporary local_id must not include its canonical prefix"
            )
        return cls(MediaSource.TEMPORARY, local_id)

    @classmethod
    def from_temporary_identity(cls, identity: str) -> TrackRef:
        ref = cls.parse(identity)
        if ref.source is not MediaSource.TEMPORARY:
            raise ValueError("identity must use the temporary media source")
        return ref
