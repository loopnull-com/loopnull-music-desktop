from __future__ import annotations

from dataclasses import dataclass

from .media_identity import TrackRef
from .playback import PlaybackItem


@dataclass(frozen=True, slots=True, init=False)
class QueueEntry:
    """One process-local queue occurrence with durable media identity."""

    entry_id: str
    item: PlaybackItem | None
    track_ref: TrackRef

    def __init__(
        self,
        entry_id: str,
        item: PlaybackItem | None,
        *,
        track_ref: TrackRef | None = None,
    ) -> None:
        if not isinstance(entry_id, str):
            raise TypeError("entry_id must be a string")
        if not entry_id.strip():
            raise ValueError("entry_id must be non-empty")
        if item is not None and not isinstance(item, PlaybackItem):
            raise TypeError("item must be a PlaybackItem or None")
        effective_ref = item.track_ref if track_ref is None and item else track_ref
        if not isinstance(effective_ref, TrackRef):
            raise TypeError("track_ref must be a TrackRef")
        if item is not None and item.track_ref != effective_ref:
            raise ValueError("item and track_ref must identify one track")
        object.__setattr__(self, "entry_id", entry_id)
        object.__setattr__(self, "item", item)
        object.__setattr__(self, "track_ref", effective_ref)

    @property
    def is_available(self) -> bool:
        return self.item is not None
