from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from .audio import AudioInspectionWarning, AudioMetadata
from .media_identity import MediaSource


class SongAvailability(Enum):
    """Whether a song's audio can currently be opened from disk."""

    AVAILABLE = "available"
    MISSING_FILE = "missing_file"


@dataclass(frozen=True, slots=True)
class TemporarySong:
    """Session-scoped external audio file."""

    identity: str
    file_path: Path
    display_title: str
    source: MediaSource
    availability: SongAvailability
    original_input: str
    metadata: AudioMetadata | None = None
    inspection_warnings: tuple[AudioInspectionWarning, ...] = ()

    def __post_init__(self) -> None:
        if self.metadata is not None and not isinstance(
            self.metadata,
            AudioMetadata,
        ):
            raise TypeError("metadata must be AudioMetadata or None")
        if type(self.inspection_warnings) is not tuple or any(
            not isinstance(warning, AudioInspectionWarning)
            for warning in self.inspection_warnings
        ):
            raise TypeError(
                "inspection_warnings must be a tuple of AudioInspectionWarning"
            )
        if self.metadata is None and self.inspection_warnings:
            raise ValueError(
                "uninspected temporary songs cannot carry inspection warnings"
            )
