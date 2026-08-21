from __future__ import annotations

from enum import Enum
from pathlib import Path

from native.core.errors import UserLibraryError
from native.domain.media_identity import MediaSource, TrackRef
from native.domain.playback import PlaybackItem
from native.domain.song import TemporarySong
from native.domain.user_library import UserSong
from native.repositories.user_library import UserLibraryRepository
from native.services.temporary_song_session import TemporarySongSession


class PlaybackItemAdapterErrorCode(str, Enum):
    """Stable application-layer failures while resolving a playback item."""

    INVALID_ID = "invalid_id"
    TEMPORARY_SONG_NOT_FOUND = "temporary_song_not_found"
    USER_SONG_NOT_FOUND = "user_song_not_found"
    FILE_NOT_FOUND = "file_not_found"
    INVALID_MEDIA_PATH = "invalid_media_path"
    DATA_ACCESS_FAILED = "data_access_failed"


class PlaybackItemAdapterError(RuntimeError):
    """Safe classified failure without leaking a local media path."""

    def __init__(
        self,
        code: PlaybackItemAdapterErrorCode,
        message: str,
    ) -> None:
        if not isinstance(code, PlaybackItemAdapterErrorCode):
            raise TypeError("code must be PlaybackItemAdapterErrorCode")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must be non-empty")
        super().__init__(message)
        self.code = code


class PlaybackItemFactory:
    """Resolve user and temporary songs into repository-free playback items."""

    def __init__(
        self,
        temporary_session: TemporarySongSession,
        user_repository: UserLibraryRepository,
    ) -> None:
        if not isinstance(temporary_session, TemporarySongSession):
            raise TypeError(
                "temporary_session must be a TemporarySongSession"
            )
        if not isinstance(user_repository, UserLibraryRepository):
            raise TypeError(
                "user_repository must be a UserLibraryRepository"
            )
        self._temporary_session = temporary_session
        self._user_repository = user_repository
        self._user_repository_ready = False

    @property
    def temporary_session(self) -> TemporarySongSession:
        return self._temporary_session

    @property
    def user_repository(self) -> UserLibraryRepository:
        return self._user_repository

    def from_temporary_song(self, identity: str) -> PlaybackItem:
        try:
            track_ref = TrackRef.from_temporary_identity(identity)
        except (TypeError, ValueError) as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_ID,
                "Temporary song identity is invalid.",
            ) from exc
        song = self._temporary_session.get(track_ref.canonical_key)
        if song is None:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.TEMPORARY_SONG_NOT_FOUND,
                "The temporary song is no longer in this session.",
            )
        return self._from_temporary_domain(song)

    def from_user_song(self, public_id: str) -> PlaybackItem:
        if not isinstance(public_id, str) or not public_id.strip():
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_ID,
                "User song identity is invalid.",
            )
        self._ensure_user_repository()
        try:
            song = self._user_repository.get_song(public_id)
        except ValueError as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_ID,
                "User song identity is invalid.",
            ) from exc
        except UserLibraryError as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.DATA_ACCESS_FAILED,
                "The user library could not be read.",
            ) from exc
        if song is None:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.USER_SONG_NOT_FOUND,
                "The user song does not exist.",
            )
        return self._from_user_domain(song)

    def from_track_ref(self, track_ref: TrackRef) -> PlaybackItem:
        """Resolve one formal media identity through its existing adapter."""

        if not isinstance(track_ref, TrackRef):
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_ID,
                "Track identity is invalid.",
            )
        if track_ref.source is MediaSource.USER:
            return self.from_user_song(track_ref.local_id)
        if track_ref.source is MediaSource.TEMPORARY:
            return self.from_temporary_song(track_ref.canonical_key)
        raise PlaybackItemAdapterError(
            PlaybackItemAdapterErrorCode.INVALID_ID,
            "Track identity uses an unknown source.",
        )

    def _ensure_user_repository(self) -> None:
        if self._user_repository_ready:
            return
        try:
            self._user_repository.initialize()
        except (OSError, UserLibraryError) as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.DATA_ACCESS_FAILED,
                "The user library could not be prepared.",
            ) from exc
        self._user_repository_ready = True

    def _from_temporary_domain(self, song: TemporarySong) -> PlaybackItem:
        metadata = song.metadata
        if metadata is None:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.DATA_ACCESS_FAILED,
                "The temporary song has no inspected metadata.",
            )
        media_path = self._require_media_file(song.file_path)
        try:
            track_ref = TrackRef.from_temporary_identity(song.identity)
        except (TypeError, ValueError) as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_ID,
                "Temporary song identity is invalid.",
            ) from exc
        return PlaybackItem(
            track_ref=track_ref,
            media_path=media_path,
            title=metadata.title,
            artist=metadata.display_artist or None,
            album=metadata.album,
        )

    def _from_user_domain(self, song: UserSong) -> PlaybackItem:
        try:
            media_path = self._user_repository.resolve_audio_path(song)
            artwork = self._user_repository.get_artwork(song.public_id)
            artwork_path = (
                None
                if artwork is None
                else self._user_repository.resolve_managed_asset_path(
                    artwork.relative_path
                )
            )
        except (OSError, UserLibraryError) as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_MEDIA_PATH,
                "The user song has an invalid managed path.",
            ) from exc
        playable_path = self._require_media_file(media_path)
        if artwork_path is not None and not self._is_regular_file(artwork_path):
            artwork_path = None
        return PlaybackItem(
            track_ref=TrackRef.user(song.public_id),
            media_path=playable_path,
            title=song.metadata.title,
            artist=song.metadata.display_artist or None,
            album=song.metadata.album,
            artwork_path=artwork_path,
        )

    @classmethod
    def _require_media_file(cls, path: Path) -> Path:
        if not isinstance(path, Path) or not path.is_absolute():
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_MEDIA_PATH,
                "The song media path is invalid.",
            )
        try:
            if not path.exists():
                raise PlaybackItemAdapterError(
                    PlaybackItemAdapterErrorCode.FILE_NOT_FOUND,
                    "The song file does not exist.",
                )
            if not path.is_file():
                raise PlaybackItemAdapterError(
                    PlaybackItemAdapterErrorCode.INVALID_MEDIA_PATH,
                    "The song media path is not a regular file.",
                )
        except PlaybackItemAdapterError:
            raise
        except OSError as exc:
            raise PlaybackItemAdapterError(
                PlaybackItemAdapterErrorCode.INVALID_MEDIA_PATH,
                "The song media path could not be inspected.",
            ) from exc
        return path

    @staticmethod
    def _is_regular_file(path: Path) -> bool:
        try:
            return path.is_file()
        except OSError:
            return False
