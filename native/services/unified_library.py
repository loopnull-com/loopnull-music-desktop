from __future__ import annotations

import logging
from collections.abc import Callable
from functools import cmp_to_key
from pathlib import Path
from typing import Final

from native.core.errors import (
    UserLibraryDatabaseCorruptError,
    UserLibraryError,
    UserSongPathError,
)
from native.domain.media_identity import MediaSource, TrackRef
from native.domain.song import TemporarySong
from native.domain.unified_library import (
    UnifiedLibraryError,
    UnifiedLibraryErrorCode,
    UnifiedLibraryQuery,
    UnifiedLibraryResult,
    UnifiedLibrarySort,
    UnifiedSong,
    UnifiedSongCandidate,
    normalize_unified_text,
)
from native.domain.user_library import UserSong
from native.repositories.user_library import UserLibraryRepository
from native.services.temporary_song_session import TemporarySongSession

_SOURCE_ORDER: Final = {
    MediaSource.USER: 0,
    MediaSource.TEMPORARY: 1,
}
_SOURCE_ERROR_CODES: Final = {
    MediaSource.USER: UnifiedLibraryErrorCode.USER_SOURCE_ERROR,
    MediaSource.TEMPORARY: UnifiedLibraryErrorCode.TEMPORARY_SOURCE_ERROR,
}


class UnifiedLibraryService:
    """Qt-independent cross-source query and TrackRef resolution boundary."""

    def __init__(
        self,
        user_repository: UserLibraryRepository,
        temporary_session: TemporarySongSession,
        *,
        logger: logging.Logger | None = None,
        file_is_regular: Callable[[Path], bool] | None = None,
    ) -> None:
        if not isinstance(user_repository, UserLibraryRepository):
            raise TypeError("user_repository must be UserLibraryRepository")
        if not isinstance(temporary_session, TemporarySongSession):
            raise TypeError("temporary_session must be TemporarySongSession")
        if file_is_regular is not None and not callable(file_is_regular):
            raise TypeError("file_is_regular must be callable or None")
        self._user_repository = user_repository
        self._temporary_session = temporary_session
        self._logger = logger or logging.getLogger(__name__)
        self._file_is_regular = file_is_regular or self._default_is_regular_file

    @property
    def user_repository(self) -> UserLibraryRepository:
        return self._user_repository

    @property
    def temporary_session(self) -> TemporarySongSession:
        return self._temporary_session

    def query(self, query: UnifiedLibraryQuery) -> UnifiedLibraryResult:
        if not isinstance(query, UnifiedLibraryQuery):
            raise UnifiedLibraryError(
                UnifiedLibraryErrorCode.INVALID_QUERY,
                "The unified-library query is invalid.",
            )

        ordered = self._ordered_candidates(query)
        total_count = len(ordered)
        page = ordered[query.offset : query.offset + query.limit]
        items = self._resolve_candidates(page)

        return UnifiedLibraryResult(
            items=tuple(items),
            total_count=total_count,
            offset=query.offset,
            limit=query.limit,
            has_more=query.offset + len(items) < total_count,
        )

    def query_by_availability(
        self,
        query: UnifiedLibraryQuery,
        *,
        available: bool,
    ) -> UnifiedLibraryResult:
        """Apply a presentation-only availability view without changing query.

        Availability is intentionally resolved by the existing source adapters;
        this method does not create a second path or identity implementation.
        """

        if not isinstance(query, UnifiedLibraryQuery):
            raise UnifiedLibraryError(
                UnifiedLibraryErrorCode.INVALID_QUERY,
                "The unified-library query is invalid.",
            )
        if type(available) is not bool:
            raise UnifiedLibraryError(
                UnifiedLibraryErrorCode.INVALID_QUERY,
                "The availability filter is invalid.",
            )
        unpaged = UnifiedLibraryQuery(
            search_text=query.search_text,
            sources=query.sources,
            sort_order=query.sort_order,
            offset=0,
            limit=query.limit,
        )
        resolved = self._resolve_candidates(self._ordered_candidates(unpaged))
        matching = [item for item in resolved if item.available is available]
        total_count = len(matching)
        items = matching[query.offset : query.offset + query.limit]
        return UnifiedLibraryResult(
            items=tuple(items),
            total_count=total_count,
            offset=query.offset,
            limit=query.limit,
            has_more=query.offset + len(items) < total_count,
        )

    def _ordered_candidates(
        self,
        query: UnifiedLibraryQuery,
    ) -> list[UnifiedSongCandidate]:
        candidates: list[UnifiedSongCandidate] = []
        for source in (MediaSource.USER, MediaSource.TEMPORARY):
            if source not in query.sources:
                continue
            try:
                candidates.extend(self._read_candidates(source, query.search_text))
            except UnifiedLibraryError:
                raise
            except Exception as exc:
                self._logger.exception(
                    "Unified candidate read failed for source=%s",
                    source.value,
                )
                raise self._source_failure(source, exc) from exc

        unique = self._deduplicate(candidates)
        matching = [
            candidate
            for candidate in unique
            if self._matches_search(candidate, query.search_text)
        ]
        ordered = sorted(
            matching,
            key=cmp_to_key(
                lambda left, right: self._compare_candidates(
                    left,
                    right,
                    query.sort_order,
                )
            ),
        )
        return ordered

    def _resolve_candidates(
        self,
        candidates: list[UnifiedSongCandidate],
    ) -> list[UnifiedSong]:
        items: list[UnifiedSong] = []
        for candidate in candidates:
            try:
                item = self._resolve_candidate(candidate)
            except UnifiedLibraryError:
                raise
            except Exception as exc:
                self._logger.exception(
                    "Unified page resolution failed for source=%s",
                    candidate.track_ref.source.value,
                )
                raise self._source_failure(
                    candidate.track_ref.source,
                    exc,
                ) from exc
            if item is None:
                raise UnifiedLibraryError(
                    _SOURCE_ERROR_CODES[candidate.track_ref.source],
                    "A selected library item changed during the query.",
                    source=candidate.track_ref.source,
                )
            items.append(item)
        return items

    def resolve(self, track_ref: TrackRef) -> UnifiedSong | None:
        if not isinstance(track_ref, TrackRef):
            raise TypeError("track_ref must be TrackRef")
        source = track_ref.source
        try:
            candidate = self._candidate_for_track_ref(track_ref)
            return (
                None
                if candidate is None
                else self._resolve_candidate(candidate)
            )
        except UnifiedLibraryError:
            raise
        except Exception as exc:
            self._logger.exception(
                "Unified track resolution failed for source=%s",
                source.value,
            )
            raise self._source_failure(source, exc) from exc

    def _read_candidates(
        self,
        source: MediaSource,
        search_text: str,
    ) -> tuple[UnifiedSongCandidate, ...]:
        if source is MediaSource.USER:
            self._ensure_user_repository()
            return tuple(
                self._candidate_from_user(song)
                for song in self._user_repository.search_songs(search_text)
            )
        if source is MediaSource.TEMPORARY:
            return tuple(
                self._candidate_from_temporary(song)
                for song in self._temporary_session.songs()
            )
        raise ValueError("unsupported media source")

    def _candidate_for_track_ref(
        self,
        track_ref: TrackRef,
    ) -> UnifiedSongCandidate | None:
        if track_ref.source is MediaSource.USER:
            self._ensure_user_repository()
            song = self._user_repository.get_song(track_ref.local_id)
            return None if song is None else self._candidate_from_user(song)
        if track_ref.source is MediaSource.TEMPORARY:
            song = self._temporary_session.get(track_ref.canonical_key)
            return (
                None if song is None else self._candidate_from_temporary(song)
            )
        return None

    @staticmethod
    def _candidate_from_user(song: UserSong) -> UnifiedSongCandidate:
        metadata = song.metadata
        if song.reference_path is not None:
            media_name = song.reference_path.name
        elif song.managed_relative_path is not None:
            media_name = song.managed_relative_path.name
        else:
            media_name = ""
        return UnifiedSongCandidate(
            track_ref=TrackRef.user(song.public_id),
            title=metadata.title,
            artist=metadata.display_artist,
            album=metadata.album or "",
            duration=metadata.duration_ms,
            media_name=media_name,
            locator=song,
        )

    @staticmethod
    def _candidate_from_temporary(
        song: TemporarySong,
    ) -> UnifiedSongCandidate:
        metadata = song.metadata
        if metadata is None:
            raise ValueError("temporary session song has no inspected metadata")
        return UnifiedSongCandidate(
            track_ref=TrackRef.from_temporary_identity(song.identity),
            title=metadata.title,
            artist=metadata.display_artist,
            album=metadata.album or "",
            duration=metadata.duration_ms,
            media_name=song.file_path.name,
            locator=song,
            artwork_expected=metadata.embedded_artwork is not None,
        )

    def _resolve_candidate(
        self,
        candidate: UnifiedSongCandidate,
    ) -> UnifiedSong | None:
        source = candidate.track_ref.source
        if source is MediaSource.USER:
            song = candidate.locator
            if not isinstance(song, UserSong):
                raise TypeError("user candidate locator must be UserSong")
            return self._resolve_user(candidate, song)
        if source is MediaSource.TEMPORARY:
            song = candidate.locator
            if not isinstance(song, TemporarySong):
                raise TypeError(
                    "temporary candidate locator must be TemporarySong"
                )
            audio_missing = not self._safe_is_regular_file(song.file_path)
            return UnifiedSong(
                track_ref=candidate.track_ref,
                title=candidate.title,
                artist=candidate.artist,
                album=candidate.album,
                duration=candidate.duration,
                resolved_audio_path=song.file_path,
                resolved_artwork_path=None,
                available=not audio_missing,
                audio_missing=audio_missing,
                artwork_missing=False,
                media_name=candidate.media_name,
            )
        raise ValueError("unsupported media source")

    def _resolve_user(
        self,
        candidate: UnifiedSongCandidate,
        song: UserSong,
    ) -> UnifiedSong:
        try:
            audio_path = self._user_repository.resolve_audio_path(song)
            artwork = self._user_repository.get_artwork(song.public_id)
            artwork_path = (
                None
                if artwork is None
                else self._user_repository.resolve_managed_asset_path(
                    artwork.relative_path
                )
            )
        except UserSongPathError as exc:
            raise UnifiedLibraryError(
                UnifiedLibraryErrorCode.PATH_RESOLUTION_ERROR,
                "A user-song path could not be resolved safely.",
                source=MediaSource.USER,
            ) from exc

        audio_missing = not self._safe_is_regular_file(audio_path)
        artwork_missing = (
            artwork_path is not None
            and not self._safe_is_regular_file(artwork_path)
        )
        return UnifiedSong(
            track_ref=candidate.track_ref,
            title=candidate.title,
            artist=candidate.artist,
            album=candidate.album,
            duration=candidate.duration,
            resolved_audio_path=audio_path,
            resolved_artwork_path=(
                None if artwork_missing else artwork_path
            ),
            available=not audio_missing,
            audio_missing=audio_missing,
            artwork_missing=artwork_missing,
            media_name=candidate.media_name,
            storage_mode=song.storage_mode,
        )

    def _ensure_user_repository(self) -> None:
        if not self._user_repository.initialized:
            self._user_repository.initialize()

    def _safe_is_regular_file(self, path: Path) -> bool:
        try:
            return bool(self._file_is_regular(path))
        except OSError:
            return False

    @staticmethod
    def _default_is_regular_file(path: Path) -> bool:
        return path.is_file()

    @staticmethod
    def _matches_search(
        candidate: UnifiedSongCandidate,
        search_text: str,
    ) -> bool:
        needle = normalize_unified_text(search_text)
        if not needle:
            return True
        return any(
            needle in normalize_unified_text(value)
            for value in (
                candidate.title,
                candidate.artist,
                candidate.album,
            )
        )

    @staticmethod
    def _deduplicate(
        candidates: list[UnifiedSongCandidate],
    ) -> list[UnifiedSongCandidate]:
        unique: dict[TrackRef, UnifiedSongCandidate] = {}
        for candidate in candidates:
            unique.setdefault(candidate.track_ref, candidate)
        return list(unique.values())

    @classmethod
    def _compare_candidates(
        cls,
        left: UnifiedSongCandidate,
        right: UnifiedSongCandidate,
        sort_order: UnifiedLibrarySort,
    ) -> int:
        if sort_order is UnifiedLibrarySort.SOURCE_ASC:
            primary_left: object = _SOURCE_ORDER[left.track_ref.source]
            primary_right: object = _SOURCE_ORDER[right.track_ref.source]
            primary = cls._compare_values(primary_left, primary_right)
        else:
            field = {
                UnifiedLibrarySort.TITLE_ASC: "title",
                UnifiedLibrarySort.TITLE_DESC: "title",
                UnifiedLibrarySort.ARTIST_ASC: "artist",
                UnifiedLibrarySort.ALBUM_ASC: "album",
            }[sort_order]
            primary = cls._compare_text(
                getattr(left, field),
                getattr(right, field),
                descending=sort_order is UnifiedLibrarySort.TITLE_DESC,
            )
        if primary:
            return primary

        left_tie = (
            cls._text_key(left.title),
            cls._text_key(left.artist),
            cls._text_key(left.album),
            _SOURCE_ORDER[left.track_ref.source],
            left.track_ref.canonical_key,
        )
        right_tie = (
            cls._text_key(right.title),
            cls._text_key(right.artist),
            cls._text_key(right.album),
            _SOURCE_ORDER[right.track_ref.source],
            right.track_ref.canonical_key,
        )
        return cls._compare_values(left_tie, right_tie)

    @classmethod
    def _compare_text(
        cls,
        left: str,
        right: str,
        *,
        descending: bool,
    ) -> int:
        left_key = cls._text_key(left)
        right_key = cls._text_key(right)
        if left_key[0] != right_key[0]:
            return cls._compare_values(left_key[0], right_key[0])
        comparison = cls._compare_values(left_key[1], right_key[1])
        return -comparison if descending else comparison

    @staticmethod
    def _text_key(value: str) -> tuple[int, str]:
        normalized = normalize_unified_text(value)
        return (1, "") if not normalized else (0, normalized)

    @staticmethod
    def _compare_values(left: object, right: object) -> int:
        if left < right:  # type: ignore[operator]
            return -1
        if left > right:  # type: ignore[operator]
            return 1
        return 0

    @staticmethod
    def _source_failure(
        source: MediaSource,
        error: Exception,
    ) -> UnifiedLibraryError:
        if isinstance(
            error,
            UserLibraryDatabaseCorruptError,
        ):
            return UnifiedLibraryError(
                UnifiedLibraryErrorCode.DATABASE_CORRUPT,
                "A selected library database is damaged.",
                source=source,
            )
        if isinstance(error, UserSongPathError):
            return UnifiedLibraryError(
                UnifiedLibraryErrorCode.PATH_RESOLUTION_ERROR,
                "A selected song path could not be resolved safely.",
                source=source,
            )
        if isinstance(error, (UserLibraryError, OSError)):
            return UnifiedLibraryError(
                _SOURCE_ERROR_CODES[source],
                f"The {source.value} library source could not be read.",
                source=source,
            )
        return UnifiedLibraryError(
            UnifiedLibraryErrorCode.UNKNOWN_ERROR,
            "The unified library is temporarily unavailable.",
            source=source,
        )
