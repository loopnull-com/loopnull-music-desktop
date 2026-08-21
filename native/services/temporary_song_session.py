from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from native.domain.external_input import (
    DuplicateExternalInput,
    ExternalInputFailure,
    ExternalInputRejectionReason,
    ExternalInputResult,
    RejectedExternalInput,
)
from native.domain.song import TemporarySong

_CROSS_BATCH_DUPLICATE_MESSAGE = (
    "File duplicates an earlier session input and was ignored."
)


class TemporarySongSessionChangeKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    CLEARED = "cleared"


@dataclass(frozen=True, slots=True)
class TemporarySongSessionChange:
    kind: TemporarySongSessionChangeKind
    identities: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.kind, TemporarySongSessionChangeKind):
            raise TypeError("kind must be TemporarySongSessionChangeKind")
        if type(self.identities) is not tuple or any(
            not isinstance(identity, str) or not identity
            for identity in self.identities
        ):
            raise TypeError("identities must be a tuple of non-empty strings")


@dataclass(frozen=True, slots=True)
class SessionMergeResult:
    """One resolver result after current-session identity deduplication."""

    added: tuple[TemporarySong, ...] = ()
    rejected: tuple[RejectedExternalInput, ...] = ()
    duplicates: tuple[DuplicateExternalInput, ...] = ()
    errors: tuple[ExternalInputFailure, ...] = ()

    @property
    def accepted_count(self) -> int:
        return len(self.added)


class TemporarySongSession:
    """Ordered, process-lifetime-only storage for resolved temporary songs."""

    def __init__(self) -> None:
        self._songs: list[TemporarySong] = []
        self._songs_by_identity: dict[str, TemporarySong] = {}
        self._change_listeners: list[
            Callable[[TemporarySongSessionChange], None]
        ] = []

    def add_result(self, result: ExternalInputResult) -> SessionMergeResult:
        if not isinstance(result, ExternalInputResult):
            raise TypeError("result must be an ExternalInputResult")

        added: list[TemporarySong] = []
        cross_batch_duplicates: list[DuplicateExternalInput] = []
        for song in result.songs:
            if not isinstance(song, TemporarySong):
                raise TypeError("result.songs must contain TemporarySong values")
            if song.metadata is None:
                raise ValueError(
                    "session songs must carry inspected audio metadata"
                )
            existing = self._songs_by_identity.get(song.identity)
            if existing is not None:
                cross_batch_duplicates.append(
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
            self._songs_by_identity[song.identity] = song
            self._songs.append(song)
            added.append(song)

        merge = SessionMergeResult(
            added=tuple(added),
            rejected=result.rejected,
            duplicates=result.duplicates + tuple(cross_batch_duplicates),
            errors=result.errors,
        )
        if merge.added:
            self._notify(
                TemporarySongSessionChange(
                    kind=TemporarySongSessionChangeKind.ADDED,
                    identities=tuple(song.identity for song in merge.added),
                )
            )
        return merge

    def songs(self) -> tuple[TemporarySong, ...]:
        return tuple(self._songs)

    def count(self) -> int:
        return len(self._songs)

    def contains(self, identity: str) -> bool:
        if not isinstance(identity, str):
            raise TypeError("identity must be a string")
        return identity in self._songs_by_identity

    def get(self, identity: str) -> TemporarySong | None:
        if not isinstance(identity, str):
            raise TypeError("identity must be a string")
        return self._songs_by_identity.get(identity)

    def remove(self, identity: str) -> bool:
        if not isinstance(identity, str):
            raise TypeError("identity must be a string")
        song = self._songs_by_identity.pop(identity, None)
        if song is None:
            return False
        self._songs.remove(song)
        self._notify(
            TemporarySongSessionChange(
                kind=TemporarySongSessionChangeKind.REMOVED,
                identities=(identity,),
            )
        )
        return True

    def clear(self) -> tuple[TemporarySong, ...]:
        removed = tuple(self._songs)
        if not removed:
            return ()
        self._songs.clear()
        self._songs_by_identity.clear()
        self._notify(
            TemporarySongSessionChange(
                kind=TemporarySongSessionChangeKind.CLEARED,
                identities=tuple(song.identity for song in removed),
            )
        )
        return removed

    def add_change_listener(
        self,
        listener: Callable[[TemporarySongSessionChange], None],
    ) -> None:
        if not callable(listener):
            raise TypeError("listener must be callable")
        if listener not in self._change_listeners:
            self._change_listeners.append(listener)

    def remove_change_listener(
        self,
        listener: Callable[[TemporarySongSessionChange], None],
    ) -> None:
        if not callable(listener):
            raise TypeError("listener must be callable")
        try:
            self._change_listeners.remove(listener)
        except ValueError:
            pass

    def _notify(self, change: TemporarySongSessionChange) -> None:
        for listener in tuple(self._change_listeners):
            try:
                listener(change)
            except Exception:
                # A view notification must not roll back an accepted session
                # mutation or prevent other listeners from synchronizing.
                continue
