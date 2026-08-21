from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Final, NoReturn, TypeVar
from uuid import uuid4

from native.core.errors import (
    UserLibraryDatabaseBusyError,
    UserLibraryDatabaseCorruptError,
    UserLibraryDatabaseError,
    UserLibraryDatabaseIdentityError,
    UserLibraryError,
    UserLibrarySchemaError,
    UserLibraryVersionTooNewError,
    UserSongConflictError,
    UserSongDataError,
    UserSongPathError,
)
from native.core.paths import PathLayout
from native.domain.audio import AudioMetadata
from native.domain.user_library import (
    FileFingerprint,
    ImportOperation,
    ImportOperationDraft,
    ImportOperationState,
    UserSong,
    UserSongArtwork,
    UserSongArtworkDraft,
    UserSongAvailability,
    UserSongDraft,
    UserSongLocation,
    UserSongStorageMode,
    canonical_location_key_for,
    normalize_managed_relative_path,
    normalize_operation_id,
    normalize_public_id,
    normalize_reference_path,
    persistent_audio_metadata,
)
from native.domain.unified_library import normalize_unified_text

from .user_library_migrations import (
    IMPORT_OPERATION_CHECK_CONSTRAINTS,
    IMPORT_OPERATION_COLUMNS,
    IMPORT_OPERATION_INDEXES,
    IMPORT_OPERATION_NOT_NULL_COLUMNS,
    IMPORT_OPERATIONS_TABLE,
    USER_LIBRARY_APPLICATION_ID,
    USER_LIBRARY_SCHEMA_VERSION,
    USER_SONG_CHECK_CONSTRAINTS,
    USER_SONG_COLUMNS,
    USER_SONG_INDEXES,
    USER_SONG_NOT_NULL_COLUMNS,
    USER_SONGS_TABLE,
    USER_SONG_ARTWORK_CHECK_CONSTRAINTS,
    USER_SONG_ARTWORK_COLUMNS,
    USER_SONG_ARTWORK_INDEXES,
    USER_SONG_ARTWORK_NOT_NULL_COLUMNS,
    USER_SONG_ARTWORK_TABLE,
    run_user_library_migrations,
)

SQLITE_BUSY_TIMEOUT_MS: Final = 2_500
SQLITE_JOURNAL_MODE: Final = "delete"
_CORRUPTION_MESSAGES: Final = (
    "file is not a database",
    "database disk image is malformed",
    "malformed database schema",
    "database corruption",
    "unsupported file format",
)
_SCHEMA_MESSAGES: Final = (
    "no such table",
    "no such column",
    "has no column named",
)
_SELECT_COLUMNS: Final = """
    id,
    public_id,
    storage_mode,
    reference_path,
    managed_relative_path,
    original_path,
    canonical_location_key,
    title,
    artists_json,
    album,
    duration_ms,
    bitrate_bps,
    sample_rate_hz,
    channels,
    availability,
    file_size,
    file_mtime_ns,
    fingerprint_algorithm,
    fingerprint_value,
    imported_at_utc,
    updated_at_utc
"""
_ARTWORK_SELECT_COLUMNS: Final = """
    artwork.id AS artwork_id,
    artwork.user_song_id AS artwork_user_song_id,
    song.public_id AS artwork_public_id,
    artwork.relative_path AS artwork_relative_path,
    artwork.mime_type AS artwork_mime_type,
    artwork.byte_size AS artwork_byte_size,
    artwork.sha256 AS artwork_sha256,
    artwork.created_at_utc AS artwork_created_at_utc
"""
_IMPORT_OPERATION_SELECT_COLUMNS: Final = """
    operation_id,
    public_id,
    storage_mode,
    state,
    staging_audio_relative_path,
    staging_artwork_relative_path,
    final_audio_relative_path,
    final_artwork_relative_path,
    created_at_utc,
    updated_at_utc
"""
_T = TypeVar("_T")


class UserLibraryRepository:
    """Short-lived, transactional access to the writable user library."""

    def __init__(
        self,
        layout: PathLayout,
        *,
        clock: Callable[[], datetime] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        if not isinstance(layout, PathLayout):
            raise TypeError("layout must be a PathLayout")
        if clock is not None and not callable(clock):
            raise TypeError("clock must be callable or None")
        self._layout = layout
        self._database_path = layout.user_library_database_file
        self._database_root = layout.database_root
        self._managed_import_root = layout.managed_import_root.resolve(
            strict=False
        )
        user_data_root = layout.user_data_root.resolve(strict=False)
        if not self._database_path.is_relative_to(self._database_root):
            raise UserLibraryDatabaseError(
                "The user library database path is outside its database root."
            )
        if not self._database_root.is_relative_to(user_data_root):
            raise UserLibraryDatabaseError(
                "The user library database root is outside user data."
            )
        if not self._managed_import_root.is_relative_to(user_data_root):
            raise UserSongPathError(
                "The managed import root is outside user data."
            )
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._logger = logger or logging.getLogger(__name__)
        self._initialized = False

    @property
    def database_path(self) -> Path:
        return self._database_path

    @property
    def managed_import_root(self) -> Path:
        return self._managed_import_root

    @property
    def initialized(self) -> bool:
        """Whether this Repository instance has completed initialization."""

        return self._initialized

    def initialize(self) -> None:
        try:
            self._database_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._logger.exception(
                "Could not create the user-library database directory"
            )
            raise UserLibraryDatabaseError(
                "The user library database directory could not be prepared."
            ) from exc

        with self._connect(
            create=True,
            configure_journal=False,
        ) as connection:
            self._validate_integrity(connection)
            application_id = self._pragma_integer(
                connection,
                "application_id",
            )
            user_version = self._pragma_integer(connection, "user_version")
            objects = self._application_objects(connection)

            if application_id == 0:
                if objects:
                    raise UserLibraryDatabaseIdentityError(
                        "The selected SQLite file is not an empty LoopNull "
                        "user library."
                    )
            elif application_id != USER_LIBRARY_APPLICATION_ID:
                raise UserLibraryDatabaseIdentityError(
                    "The SQLite application identity does not match the "
                    "LoopNull user library."
                )
            if user_version > USER_LIBRARY_SCHEMA_VERSION:
                raise UserLibraryVersionTooNewError(
                    "The user library database was created by a newer "
                    "application."
                )
            if (
                application_id == USER_LIBRARY_APPLICATION_ID
                and user_version == 0
                and objects
            ):
                raise UserLibrarySchemaError(
                    "Version zero of the user library must not contain "
                    "application objects."
                )

            self._configure_journal_mode(connection)
            if user_version < USER_LIBRARY_SCHEMA_VERSION:
                run_user_library_migrations(
                    connection,
                    current_version=user_version,
                )

            final_application_id = self._pragma_integer(
                connection,
                "application_id",
            )
            final_version = self._pragma_integer(connection, "user_version")
            if final_application_id != USER_LIBRARY_APPLICATION_ID:
                raise UserLibraryDatabaseIdentityError(
                    "The user library application identity is missing."
                )
            if final_version != USER_LIBRARY_SCHEMA_VERSION:
                raise UserLibrarySchemaError(
                    "The user library schema version is incompatible."
                )
            self._validate_schema(connection)
            self._validate_persisted_rows(connection)
        self._initialized = True

    def count_songs(self) -> int:
        row = self._fetch_one(
            "SELECT COUNT(*) AS song_count FROM user_songs"
        )
        if row is None or type(row["song_count"]) is not int:
            raise UserSongDataError(
                "The user library count query returned invalid data."
            )
        return row["song_count"]

    def get_song(self, public_id: str) -> UserSong | None:
        normalized_id = normalize_public_id(public_id)
        row = self._fetch_one(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            WHERE public_id = ?
            """,
            (normalized_id,),
        )
        return None if row is None else self._song_from_row(row)

    def list_songs(
        self,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[UserSong, ...]:
        self._validate_page_arguments(offset=offset, limit=limit)
        rows = self._fetch_all(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            ORDER BY imported_at_utc ASC, public_id ASC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        )
        return tuple(self._song_from_row(row) for row in rows)

    def search_songs(self, search_text: str = "") -> tuple[UserSong, ...]:
        """Return lightweight rows matching common cross-source text fields.

        Matching is deliberately repeated by ``UnifiedLibraryService`` so this
        Repository method is only a safe candidate prefilter.
        """

        if not isinstance(search_text, str):
            raise TypeError("search_text must be a string")
        normalized_search = normalize_unified_text(search_text.strip())
        rows = self._fetch_all(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            ORDER BY public_id ASC
            """
        )
        songs = tuple(self._song_from_row(row) for row in rows)
        if not normalized_search:
            return songs
        return tuple(
            song
            for song in songs
            if any(
                normalized_search in normalize_unified_text(value)
                for value in (
                    song.metadata.title,
                    song.metadata.display_artist,
                    song.metadata.album or "",
                )
            )
        )

    def add_song(self, draft: UserSongDraft) -> UserSong:
        if not isinstance(draft, UserSongDraft):
            raise TypeError("draft must be UserSongDraft")
        return self._write(
            lambda connection: self._insert_song(connection, draft),
            action="add a user song",
        )

    def add_song_with_artwork(
        self,
        draft: UserSongDraft,
        artwork: UserSongArtworkDraft | None,
    ) -> UserSong:
        if not isinstance(draft, UserSongDraft):
            raise TypeError("draft must be UserSongDraft")
        if artwork is not None and not isinstance(
            artwork,
            UserSongArtworkDraft,
        ):
            raise TypeError("artwork must be UserSongArtworkDraft or None")

        def operation(connection: sqlite3.Connection) -> UserSong:
            song = self._insert_song(connection, draft)
            if artwork is not None:
                self._insert_artwork(connection, song, artwork)
            return song

        return self._write(
            operation,
            action="add a user song with artwork",
        )

    def get_artwork(self, public_id: str) -> UserSongArtwork | None:
        normalized_id = normalize_public_id(public_id)
        row = self._fetch_one(
            f"""
            SELECT {_ARTWORK_SELECT_COLUMNS}
            FROM user_song_artwork AS artwork
            JOIN user_songs AS song ON song.id = artwork.user_song_id
            WHERE song.public_id = ?
            """,
            (normalized_id,),
        )
        return None if row is None else self._artwork_from_row(row)

    def create_import_operation(
        self,
        draft: ImportOperationDraft,
    ) -> ImportOperation:
        if not isinstance(draft, ImportOperationDraft):
            raise TypeError("draft must be ImportOperationDraft")
        self._validate_import_operation_paths(draft)
        timestamp = self._format_utc(self._utc_now())

        def operation(connection: sqlite3.Connection) -> ImportOperation:
            try:
                connection.execute(
                    """
                    INSERT INTO import_operations (
                        operation_id,
                        public_id,
                        storage_mode,
                        state,
                        staging_audio_relative_path,
                        staging_artwork_relative_path,
                        final_audio_relative_path,
                        final_artwork_relative_path,
                        created_at_utc,
                        updated_at_utc
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        draft.operation_id,
                        draft.public_id,
                        draft.storage_mode.value,
                        draft.state.value,
                        self._relative_text(
                            draft.staging_audio_relative_path
                        ),
                        self._relative_text(
                            draft.staging_artwork_relative_path
                        ),
                        self._relative_text(draft.final_audio_relative_path),
                        self._relative_text(
                            draft.final_artwork_relative_path
                        ),
                        timestamp,
                        timestamp,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise UserSongConflictError(
                    "An import operation with this identity already exists."
                ) from exc
            return self._require_import_operation(
                connection,
                draft.operation_id,
            )

        return self._write(operation, action="create an import operation")

    def get_import_operation(
        self,
        operation_id: str,
    ) -> ImportOperation | None:
        normalized_id = normalize_operation_id(operation_id)
        row = self._fetch_one(
            f"""
            SELECT {_IMPORT_OPERATION_SELECT_COLUMNS}
            FROM import_operations
            WHERE operation_id = ?
            """,
            (normalized_id,),
        )
        return None if row is None else self._import_operation_from_row(row)

    def list_import_operation_ids(self) -> list[str]:
        rows = self._fetch_all(
            """
            SELECT operation_id
            FROM import_operations
            ORDER BY created_at_utc ASC, operation_id ASC
            """
        )
        return [str(row["operation_id"]) for row in rows]

    def list_import_operations(self) -> list[ImportOperation]:
        rows = self._fetch_all(
            f"""
            SELECT {_IMPORT_OPERATION_SELECT_COLUMNS}
            FROM import_operations
            ORDER BY created_at_utc ASC, operation_id ASC
            """
        )
        return [self._import_operation_from_row(row) for row in rows]

    def update_import_operation_state(
        self,
        operation_id: str,
        state: ImportOperationState,
    ) -> ImportOperation:
        normalized_id = normalize_operation_id(operation_id)
        if not isinstance(state, ImportOperationState):
            raise TypeError("state must be ImportOperationState")

        def operation(connection: sqlite3.Connection) -> ImportOperation:
            current = self._select_import_operation(
                connection,
                normalized_id,
            )
            if current is None:
                raise UserLibraryDatabaseError(
                    "The import operation no longer exists."
                )
            if current.state is state:
                return current
            expected_next = {
                ImportOperationState.PREPARING: ImportOperationState.STAGED,
                ImportOperationState.STAGED: (
                    ImportOperationState.FILES_COMMITTED
                ),
            }.get(current.state)
            if state is not expected_next:
                raise UserSongDataError(
                    "The import operation state transition is invalid."
                )
            updated_at = self._next_updated_timestamp(current.updated_at)
            connection.execute(
                """
                UPDATE import_operations
                SET state = ?, updated_at_utc = ?
                WHERE operation_id = ?
                """,
                (state.value, updated_at, normalized_id),
            )
            return self._require_import_operation(connection, normalized_id)

        return self._write(
            operation,
            action="update an import operation",
        )

    def delete_import_operation(self, operation_id: str) -> bool:
        normalized_id = normalize_operation_id(operation_id)

        def operation(connection: sqlite3.Connection) -> bool:
            cursor = connection.execute(
                "DELETE FROM import_operations WHERE operation_id = ?",
                (normalized_id,),
            )
            return cursor.rowcount == 1

        return self._write(operation, action="delete an import operation")

    def commit_import(
        self,
        draft: UserSongDraft,
        artwork: UserSongArtworkDraft | None,
        operation_id: str,
    ) -> UserSong:
        if not isinstance(draft, UserSongDraft):
            raise TypeError("draft must be UserSongDraft")
        if draft.public_id is None:
            raise ValueError("an import draft must contain its public_id")
        if artwork is not None and not isinstance(
            artwork,
            UserSongArtworkDraft,
        ):
            raise TypeError("artwork must be UserSongArtworkDraft or None")
        normalized_operation_id = normalize_operation_id(operation_id)

        def operation(connection: sqlite3.Connection) -> UserSong:
            pending = self._select_import_operation(
                connection,
                normalized_operation_id,
            )
            if pending is None:
                raise UserLibraryDatabaseError(
                    "The import operation no longer exists."
                )
            if pending.state is not ImportOperationState.FILES_COMMITTED:
                raise UserLibraryDatabaseError(
                    "The import operation has not committed its files."
                )
            if pending.public_id != draft.public_id:
                raise UserSongDataError(
                    "The import operation does not match the song identity."
                )
            if (
                pending.final_audio_relative_path
                != draft.managed_relative_path
            ):
                raise UserSongDataError(
                    "The import operation does not match the audio asset."
                )
            pending_artwork = pending.final_artwork_relative_path
            requested_artwork = (
                None if artwork is None else artwork.relative_path
            )
            if pending_artwork != requested_artwork:
                raise UserSongDataError(
                    "The import operation does not match the artwork asset."
                )

            song = self._insert_song(connection, draft)
            if artwork is not None:
                self._insert_artwork(connection, song, artwork)
            cursor = connection.execute(
                "DELETE FROM import_operations WHERE operation_id = ?",
                (normalized_operation_id,),
            )
            if cursor.rowcount != 1:
                raise UserLibraryDatabaseError(
                    "The committed import operation could not be removed."
                )
            return song

        return self._write(operation, action="commit a user-song import")

    def update_metadata(
        self,
        public_id: str,
        metadata: AudioMetadata,
    ) -> UserSong | None:
        normalized_id = normalize_public_id(public_id)
        persistent = persistent_audio_metadata(metadata)
        values = (
            persistent.title,
            self._encode_artists(persistent.artists),
            persistent.album,
            persistent.duration_ms,
            persistent.bitrate_bps,
            persistent.sample_rate_hz,
            persistent.channels,
        )

        def operation(connection: sqlite3.Connection) -> UserSong | None:
            current = self._select_song(connection, normalized_id)
            if current is None:
                return None
            if current.metadata == persistent:
                return current
            updated_at = self._next_updated_timestamp(current.updated_at)
            connection.execute(
                """
                UPDATE user_songs
                SET
                    title = ?,
                    artists_json = ?,
                    album = ?,
                    duration_ms = ?,
                    bitrate_bps = ?,
                    sample_rate_hz = ?,
                    channels = ?,
                    updated_at_utc = ?
                WHERE public_id = ?
                """,
                (*values, updated_at, normalized_id),
            )
            return self._require_updated_song(connection, normalized_id)

        return self._write(operation, action="update user-song metadata")

    def update_availability(
        self,
        public_id: str,
        availability: UserSongAvailability,
    ) -> UserSong | None:
        normalized_id = normalize_public_id(public_id)
        if not isinstance(availability, UserSongAvailability):
            raise TypeError("availability must be UserSongAvailability")

        def operation(connection: sqlite3.Connection) -> UserSong | None:
            current = self._select_song(connection, normalized_id)
            if current is None:
                return None
            if current.availability is availability:
                return current
            updated_at = self._next_updated_timestamp(current.updated_at)
            connection.execute(
                """
                UPDATE user_songs
                SET availability = ?, updated_at_utc = ?
                WHERE public_id = ?
                """,
                (availability.value, updated_at, normalized_id),
            )
            return self._require_updated_song(connection, normalized_id)

        return self._write(operation, action="update user-song availability")

    def update_location(
        self,
        public_id: str,
        location: UserSongLocation,
        *,
        availability: UserSongAvailability | None = None,
        file_size: int | None = None,
        file_mtime_ns: int | None = None,
    ) -> UserSong | None:
        normalized_id = normalize_public_id(public_id)
        normalized_location = self._validated_location(location)
        if availability is not None and not isinstance(
            availability,
            UserSongAvailability,
        ):
            raise TypeError("availability must be UserSongAvailability or None")
        for field_name, value in (
            ("file_size", file_size),
            ("file_mtime_ns", file_mtime_ns),
        ):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(
                    f"{field_name} must be a non-negative integer or None"
                )

        def operation(connection: sqlite3.Connection) -> UserSong | None:
            current = self._select_song(connection, normalized_id)
            if current is None:
                return None
            next_availability = availability or current.availability
            next_file_size = (
                current.file_size if file_size is None else file_size
            )
            next_file_mtime = (
                current.file_mtime_ns
                if file_mtime_ns is None
                else file_mtime_ns
            )
            if (
                current.location == normalized_location
                and current.availability is next_availability
                and current.file_size == next_file_size
                and current.file_mtime_ns == next_file_mtime
            ):
                return current
            updated_at = self._next_updated_timestamp(current.updated_at)
            connection.execute(
                """
                UPDATE user_songs
                SET
                    storage_mode = ?,
                    reference_path = ?,
                    managed_relative_path = ?,
                    original_path = ?,
                    canonical_location_key = ?,
                    availability = ?,
                    file_size = ?,
                    file_mtime_ns = ?,
                    updated_at_utc = ?
                WHERE public_id = ?
                """,
                (
                    normalized_location.storage_mode.value,
                    (
                        None
                        if normalized_location.reference_path is None
                        else str(normalized_location.reference_path)
                    ),
                    (
                        None
                        if normalized_location.managed_relative_path is None
                        else normalized_location.managed_relative_path.as_posix()
                    ),
                    (
                        None
                        if normalized_location.original_path is None
                        else str(normalized_location.original_path)
                    ),
                    normalized_location.canonical_location_key,
                    next_availability.value,
                    next_file_size,
                    next_file_mtime,
                    updated_at,
                    normalized_id,
                ),
            )
            return self._require_updated_song(connection, normalized_id)

        return self._write(operation, action="update a user-song location")

    def update_fingerprint(
        self,
        public_id: str,
        fingerprint: FileFingerprint | None,
    ) -> UserSong | None:
        normalized_id = normalize_public_id(public_id)
        algorithm, value = self._fingerprint_values(fingerprint)

        def operation(connection: sqlite3.Connection) -> UserSong | None:
            current = self._select_song(connection, normalized_id)
            if current is None:
                return None
            if current.fingerprint == fingerprint:
                return current
            updated_at = self._next_updated_timestamp(current.updated_at)
            connection.execute(
                """
                UPDATE user_songs
                SET
                    fingerprint_algorithm = ?,
                    fingerprint_value = ?,
                    updated_at_utc = ?
                WHERE public_id = ?
                """,
                (algorithm, value, updated_at, normalized_id),
            )
            return self._require_updated_song(connection, normalized_id)

        return self._write(operation, action="update a user-song fingerprint")

    def relocate_reference_song(
        self,
        public_id: str,
        *,
        reference_path: Path,
        metadata: AudioMetadata,
        fingerprint: FileFingerprint,
        file_size: int,
        file_mtime_ns: int,
    ) -> UserSong | None:
        normalized_id = normalize_public_id(public_id)
        normalized_path = normalize_reference_path(
            reference_path,
            field="reference_path",
        )
        persistent = persistent_audio_metadata(metadata)
        if not isinstance(fingerprint, FileFingerprint):
            raise TypeError("fingerprint must be FileFingerprint")
        for field_name, value in (
            ("file_size", file_size),
            ("file_mtime_ns", file_mtime_ns),
        ):
            if type(value) is not int or value < 0:
                raise ValueError(
                    f"{field_name} must be a non-negative integer"
                )

        def operation(connection: sqlite3.Connection) -> UserSong | None:
            current = self._select_song(connection, normalized_id)
            if current is None:
                return None
            if current.storage_mode is not UserSongStorageMode.REFERENCE:
                raise UserSongDataError(
                    "Only referenced user songs can be relocated."
                )
            if (
                current.fingerprint is not None
                and current.fingerprint != fingerprint
            ):
                raise UserSongConflictError(
                    "The relocation fingerprint does not match the user song."
                )
            updated_at = self._next_updated_timestamp(current.updated_at)
            connection.execute(
                """
                UPDATE user_songs
                SET
                    reference_path = ?,
                    canonical_location_key = ?,
                    title = ?,
                    artists_json = ?,
                    album = ?,
                    duration_ms = ?,
                    bitrate_bps = ?,
                    sample_rate_hz = ?,
                    channels = ?,
                    availability = ?,
                    file_size = ?,
                    file_mtime_ns = ?,
                    fingerprint_algorithm = ?,
                    fingerprint_value = ?,
                    updated_at_utc = ?
                WHERE public_id = ?
                """,
                (
                    str(normalized_path),
                    UserSongLocation(
                        storage_mode=UserSongStorageMode.REFERENCE,
                        reference_path=normalized_path,
                    ).canonical_location_key,
                    persistent.title,
                    self._encode_artists(persistent.artists),
                    persistent.album,
                    persistent.duration_ms,
                    persistent.bitrate_bps,
                    persistent.sample_rate_hz,
                    persistent.channels,
                    UserSongAvailability.AVAILABLE.value,
                    file_size,
                    file_mtime_ns,
                    fingerprint.algorithm,
                    fingerprint.value,
                    updated_at,
                    normalized_id,
                ),
            )
            return self._require_updated_song(connection, normalized_id)

        return self._write(operation, action="relocate a referenced user song")

    def delete_song(self, public_id: str) -> bool:
        normalized_id = normalize_public_id(public_id)

        def operation(connection: sqlite3.Connection) -> bool:
            cursor = connection.execute(
                "DELETE FROM user_songs WHERE public_id = ?",
                (normalized_id,),
            )
            return cursor.rowcount == 1

        return self._write(operation, action="delete a user-song record")

    def find_by_location_key(
        self,
        canonical_location_key: str,
    ) -> list[UserSong]:
        if not isinstance(canonical_location_key, str):
            raise TypeError("canonical_location_key must be a string")
        if (
            not canonical_location_key
            or canonical_location_key != canonical_location_key.strip()
            or canonical_location_key != canonical_location_key.casefold()
            or not canonical_location_key.startswith(("reference:", "managed:"))
        ):
            raise ValueError("canonical_location_key must be canonical")
        rows = self._fetch_all(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            WHERE canonical_location_key = ?
            ORDER BY id ASC
            """,
            (canonical_location_key,),
        )
        return [self._song_from_row(row) for row in rows]

    def find_by_fingerprint(
        self,
        fingerprint: FileFingerprint,
    ) -> list[UserSong]:
        if not isinstance(fingerprint, FileFingerprint):
            raise TypeError("fingerprint must be FileFingerprint")
        rows = self._fetch_all(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            WHERE
                fingerprint_algorithm = ?
                AND fingerprint_value = ?
            ORDER BY id ASC
            """,
            (fingerprint.algorithm, fingerprint.value),
        )
        return [self._song_from_row(row) for row in rows]

    def resolve_audio_path(self, song: UserSong) -> Path:
        if not isinstance(song, UserSong):
            raise TypeError("song must be UserSong")
        if song.storage_mode is UserSongStorageMode.REFERENCE:
            if song.reference_path is None:
                raise UserSongPathError(
                    "A referenced user song has no reference path."
                )
            return normalize_reference_path(
                song.reference_path,
                field="reference_path",
            )
        if song.managed_relative_path is None:
            raise UserSongPathError(
                "A managed user song has no managed relative path."
            )
        return self._resolve_managed_path(song.managed_relative_path)

    def resolve_managed_asset_path(
        self,
        relative_path: Path | PurePosixPath,
    ) -> Path:
        return self._resolve_managed_path(relative_path)

    def _insert_song(
        self,
        connection: sqlite3.Connection,
        draft: UserSongDraft,
    ) -> UserSong:
        public_id = (
            str(uuid4())
            if draft.public_id is None
            else normalize_public_id(draft.public_id)
        )
        metadata = persistent_audio_metadata(draft.metadata)
        location = self._validated_location(draft.location)
        fingerprint_algorithm, fingerprint_value = self._fingerprint_values(
            draft.fingerprint
        )
        timestamp = self._format_utc(self._utc_now())
        values = (
            public_id,
            location.storage_mode.value,
            (
                None
                if location.reference_path is None
                else str(location.reference_path)
            ),
            self._relative_text(location.managed_relative_path),
            (
                None
                if location.original_path is None
                else str(location.original_path)
            ),
            location.canonical_location_key,
            metadata.title,
            self._encode_artists(metadata.artists),
            metadata.album,
            metadata.duration_ms,
            metadata.bitrate_bps,
            metadata.sample_rate_hz,
            metadata.channels,
            draft.availability.value,
            draft.file_size,
            draft.file_mtime_ns,
            fingerprint_algorithm,
            fingerprint_value,
            timestamp,
            timestamp,
        )
        try:
            cursor = connection.execute(
                """
                INSERT INTO user_songs (
                    public_id,
                    storage_mode,
                    reference_path,
                    managed_relative_path,
                    original_path,
                    canonical_location_key,
                    title,
                    artists_json,
                    album,
                    duration_ms,
                    bitrate_bps,
                    sample_rate_hz,
                    channels,
                    availability,
                    file_size,
                    file_mtime_ns,
                    fingerprint_algorithm,
                    fingerprint_value,
                    imported_at_utc,
                    updated_at_utc
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                values,
            )
        except sqlite3.IntegrityError as exc:
            if "public_id" in str(exc).casefold():
                raise UserSongConflictError(
                    "A user song with this public identity already exists."
                ) from exc
            raise UserSongDataError(
                "The user song violated a database constraint."
            ) from exc
        row = connection.execute(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            WHERE id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
        if row is None:
            raise UserLibraryDatabaseError(
                "The inserted user song could not be restored."
            )
        return self._song_from_row(row)

    def _insert_artwork(
        self,
        connection: sqlite3.Connection,
        song: UserSong,
        draft: UserSongArtworkDraft,
    ) -> UserSongArtwork:
        self._resolve_managed_path(draft.relative_path)
        timestamp = self._format_utc(self._utc_now())
        try:
            cursor = connection.execute(
                """
                INSERT INTO user_song_artwork (
                    user_song_id,
                    relative_path,
                    mime_type,
                    byte_size,
                    sha256,
                    created_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    song.database_id,
                    draft.relative_path.as_posix(),
                    draft.mime_type,
                    draft.byte_size,
                    draft.sha256,
                    timestamp,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise UserSongDataError(
                "The user-song artwork violated a database constraint."
            ) from exc
        row = connection.execute(
            f"""
            SELECT {_ARTWORK_SELECT_COLUMNS}
            FROM user_song_artwork AS artwork
            JOIN user_songs AS song ON song.id = artwork.user_song_id
            WHERE artwork.id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()
        if row is None:
            raise UserLibraryDatabaseError(
                "The inserted user-song artwork could not be restored."
            )
        return self._artwork_from_row(row)

    def _select_import_operation(
        self,
        connection: sqlite3.Connection,
        operation_id: str,
    ) -> ImportOperation | None:
        row = connection.execute(
            f"""
            SELECT {_IMPORT_OPERATION_SELECT_COLUMNS}
            FROM import_operations
            WHERE operation_id = ?
            """,
            (operation_id,),
        ).fetchone()
        return None if row is None else self._import_operation_from_row(row)

    def _require_import_operation(
        self,
        connection: sqlite3.Connection,
        operation_id: str,
    ) -> ImportOperation:
        operation = self._select_import_operation(connection, operation_id)
        if operation is None:
            raise UserLibraryDatabaseError(
                "The import operation could not be restored."
            )
        return operation

    @staticmethod
    def _relative_text(
        value: PurePosixPath | None,
    ) -> str | None:
        return None if value is None else value.as_posix()

    def _validate_import_operation_paths(
        self,
        operation: ImportOperationDraft | ImportOperation,
    ) -> None:
        for relative_path in (
            operation.staging_audio_relative_path,
            operation.staging_artwork_relative_path,
            operation.final_audio_relative_path,
            operation.final_artwork_relative_path,
        ):
            if relative_path is not None:
                self._resolve_managed_path(relative_path)

    def _artwork_from_row(self, row: sqlite3.Row) -> UserSongArtwork:
        try:
            return UserSongArtwork(
                database_id=self._required_positive_integer(
                    row["artwork_id"],
                    field="artwork_id",
                ),
                user_song_database_id=self._required_positive_integer(
                    row["artwork_user_song_id"],
                    field="artwork_user_song_id",
                ),
                public_id=self._required_text(
                    row["artwork_public_id"],
                    field="artwork_public_id",
                ),
                relative_path=PurePosixPath(
                    self._required_text(
                        row["artwork_relative_path"],
                        field="artwork_relative_path",
                    )
                ),
                mime_type=self._required_text(
                    row["artwork_mime_type"],
                    field="artwork_mime_type",
                ),
                byte_size=self._required_positive_integer(
                    row["artwork_byte_size"],
                    field="artwork_byte_size",
                ),
                sha256=self._required_text(
                    row["artwork_sha256"],
                    field="artwork_sha256",
                ),
                created_at=self._parse_utc(
                    row["artwork_created_at_utc"],
                    field="artwork_created_at_utc",
                ),
            )
        except UserLibraryError:
            raise
        except (TypeError, ValueError) as exc:
            raise UserSongDataError(
                "Stored user-song artwork data is invalid."
            ) from exc

    def _import_operation_from_row(
        self,
        row: sqlite3.Row,
    ) -> ImportOperation:
        try:
            return ImportOperation(
                operation_id=self._required_text(
                    row["operation_id"],
                    field="operation_id",
                ),
                public_id=self._required_text(
                    row["public_id"],
                    field="public_id",
                ),
                storage_mode=UserSongStorageMode(
                    self._required_text(
                        row["storage_mode"],
                        field="storage_mode",
                    )
                ),
                state=ImportOperationState(
                    self._required_text(row["state"], field="state")
                ),
                staging_audio_relative_path=self._optional_relative_path(
                    row["staging_audio_relative_path"],
                    field="staging_audio_relative_path",
                ),
                staging_artwork_relative_path=self._optional_relative_path(
                    row["staging_artwork_relative_path"],
                    field="staging_artwork_relative_path",
                ),
                final_audio_relative_path=self._optional_relative_path(
                    row["final_audio_relative_path"],
                    field="final_audio_relative_path",
                ),
                final_artwork_relative_path=self._optional_relative_path(
                    row["final_artwork_relative_path"],
                    field="final_artwork_relative_path",
                ),
                created_at=self._parse_utc(
                    row["created_at_utc"],
                    field="created_at_utc",
                ),
                updated_at=self._parse_utc(
                    row["updated_at_utc"],
                    field="updated_at_utc",
                ),
            )
        except UserLibraryError:
            raise
        except (TypeError, ValueError) as exc:
            raise UserSongDataError(
                "Stored import-operation data is invalid."
            ) from exc

    def _optional_relative_path(
        self,
        value: object,
        *,
        field: str,
    ) -> PurePosixPath | None:
        text = self._optional_text(value, field=field)
        return None if text is None else PurePosixPath(text)

    def _validated_location(
        self,
        location: UserSongLocation,
    ) -> UserSongLocation:
        if not isinstance(location, UserSongLocation):
            raise TypeError("location must be UserSongLocation")
        if location.storage_mode is UserSongStorageMode.MANAGED:
            assert location.managed_relative_path is not None
            self._resolve_managed_path(location.managed_relative_path)
        expected_key = canonical_location_key_for(
            location.storage_mode,
            reference_path=location.reference_path,
            managed_relative_path=location.managed_relative_path,
        )
        if location.canonical_location_key != expected_key:
            raise UserSongPathError(
                "The user-song canonical location key is inconsistent."
            )
        return location

    def _resolve_managed_path(
        self,
        relative_path: Path | PurePosixPath,
    ) -> Path:
        try:
            normalized = normalize_managed_relative_path(relative_path)
            resolved = self._managed_import_root.joinpath(
                *normalized.parts
            ).resolve(strict=False)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            raise UserSongPathError(
                "The managed user-song path is invalid."
            ) from exc
        if not resolved.is_relative_to(self._managed_import_root):
            raise UserSongPathError(
                "The managed user-song path escapes the managed import root."
            )
        return resolved

    def _utc_now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime):
            raise TypeError("clock must return datetime")
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return value.astimezone(timezone.utc)

    def _next_updated_timestamp(self, previous: datetime) -> str:
        now = self._utc_now()
        if now <= previous:
            now = previous + timedelta(microseconds=1)
        return self._format_utc(now)

    @staticmethod
    def _format_utc(value: datetime) -> str:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return (
            value.astimezone(timezone.utc)
            .isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )

    @classmethod
    def _parse_utc(cls, value: object, *, field: str) -> datetime:
        if not isinstance(value, str) or not value.endswith("Z"):
            raise UserSongDataError(
                f"Stored {field} is not a UTC ISO 8601 timestamp."
            )
        try:
            parsed = datetime.fromisoformat(f"{value[:-1]}+00:00")
        except ValueError as exc:
            raise UserSongDataError(
                f"Stored {field} is not a UTC ISO 8601 timestamp."
            ) from exc
        if cls._format_utc(parsed) != value:
            raise UserSongDataError(
                f"Stored {field} is not in the canonical UTC format."
            )
        return parsed

    @staticmethod
    def _encode_artists(artists: tuple[str, ...]) -> str:
        return json.dumps(
            list(artists),
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @staticmethod
    def _parse_artists(value: object) -> tuple[str, ...]:
        if not isinstance(value, str):
            raise UserSongDataError("Stored artists_json must be text.")
        try:
            document = json.loads(value)
        except json.JSONDecodeError as exc:
            raise UserSongDataError(
                "Stored artists_json is not valid JSON."
            ) from exc
        if not isinstance(document, list) or any(
            not isinstance(artist, str) or not artist.strip()
            for artist in document
        ):
            raise UserSongDataError(
                "Stored artists_json must be an array of non-empty strings."
            )
        if len(set(document)) != len(document):
            raise UserSongDataError(
                "Stored artists_json must not contain duplicates."
            )
        return tuple(document)

    @staticmethod
    def _fingerprint_values(
        fingerprint: FileFingerprint | None,
    ) -> tuple[str | None, str | None]:
        if fingerprint is None:
            return None, None
        if not isinstance(fingerprint, FileFingerprint):
            raise TypeError("fingerprint must be FileFingerprint or None")
        return fingerprint.algorithm, fingerprint.value

    @staticmethod
    def _required_text(value: object, *, field: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise UserSongDataError(f"Stored {field} must be non-empty text.")
        return value

    @staticmethod
    def _optional_text(value: object, *, field: str) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise UserSongDataError(
                f"Stored {field} must be non-empty text or NULL."
            )
        return value

    @staticmethod
    def _required_non_negative_integer(
        value: object,
        *,
        field: str,
    ) -> int:
        if type(value) is not int or value < 0:
            raise UserSongDataError(
                f"Stored {field} must be a non-negative integer."
            )
        return value

    @staticmethod
    def _required_positive_integer(
        value: object,
        *,
        field: str,
    ) -> int:
        if type(value) is not int or value <= 0:
            raise UserSongDataError(
                f"Stored {field} must be a positive integer."
            )
        return value

    @staticmethod
    def _optional_positive_integer(
        value: object,
        *,
        field: str,
    ) -> int | None:
        if value is None:
            return None
        if type(value) is not int or value <= 0:
            raise UserSongDataError(
                f"Stored {field} must be a positive integer or NULL."
            )
        return value

    def _song_from_row(self, row: sqlite3.Row) -> UserSong:
        database_id = self._required_positive_integer(
            row["id"],
            field="id",
        )
        try:
            storage_mode = UserSongStorageMode(row["storage_mode"])
        except (TypeError, ValueError) as exc:
            raise UserSongDataError(
                f"Stored storage_mode is invalid for row {database_id}."
            ) from exc
        try:
            availability = UserSongAvailability(row["availability"])
        except (TypeError, ValueError) as exc:
            raise UserSongDataError(
                f"Stored availability is invalid for row {database_id}."
            ) from exc

        try:
            reference_text = self._optional_text(
                row["reference_path"],
                field="reference_path",
            )
            managed_text = self._optional_text(
                row["managed_relative_path"],
                field="managed_relative_path",
            )
            original_text = self._optional_text(
                row["original_path"],
                field="original_path",
            )
            location = UserSongLocation(
                storage_mode=storage_mode,
                reference_path=(
                    None if reference_text is None else Path(reference_text)
                ),
                managed_relative_path=(
                    None
                    if managed_text is None
                    else PurePosixPath(managed_text)
                ),
                original_path=(
                    None if original_text is None else Path(original_text)
                ),
            )
            self._validated_location(location)
            canonical_key = self._required_text(
                row["canonical_location_key"],
                field="canonical_location_key",
            )
            if canonical_key != location.canonical_location_key:
                raise ValueError("canonical key mismatch")
        except UserSongPathError:
            raise
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            raise UserSongPathError(
                f"Stored location is invalid for row {database_id}."
            ) from exc

        algorithm = row["fingerprint_algorithm"]
        fingerprint_value = row["fingerprint_value"]
        if algorithm is None and fingerprint_value is None:
            fingerprint = None
        elif isinstance(algorithm, str) and isinstance(
            fingerprint_value,
            str,
        ):
            try:
                fingerprint = FileFingerprint(algorithm, fingerprint_value)
            except (TypeError, ValueError) as exc:
                raise UserSongDataError(
                    f"Stored fingerprint is invalid for row {database_id}."
                ) from exc
        else:
            raise UserSongDataError(
                f"Stored fingerprint pair is invalid for row {database_id}."
            )

        metadata = AudioMetadata(
            title=self._required_text(row["title"], field="title"),
            artists=self._parse_artists(row["artists_json"]),
            album=self._optional_text(row["album"], field="album"),
            duration_ms=self._required_positive_integer(
                row["duration_ms"],
                field="duration_ms",
            ),
            bitrate_bps=self._optional_positive_integer(
                row["bitrate_bps"],
                field="bitrate_bps",
            ),
            sample_rate_hz=self._optional_positive_integer(
                row["sample_rate_hz"],
                field="sample_rate_hz",
            ),
            channels=self._optional_positive_integer(
                row["channels"],
                field="channels",
            ),
            embedded_artwork=None,
        )
        try:
            return UserSong(
                database_id=database_id,
                public_id=self._required_text(
                    row["public_id"],
                    field="public_id",
                ),
                storage_mode=storage_mode,
                reference_path=location.reference_path,
                managed_relative_path=location.managed_relative_path,
                original_path=location.original_path,
                canonical_location_key=canonical_key,
                metadata=metadata,
                availability=availability,
                file_size=self._required_non_negative_integer(
                    row["file_size"],
                    field="file_size",
                ),
                file_mtime_ns=self._required_non_negative_integer(
                    row["file_mtime_ns"],
                    field="file_mtime_ns",
                ),
                fingerprint=fingerprint,
                imported_at=self._parse_utc(
                    row["imported_at_utc"],
                    field="imported_at_utc",
                ),
                updated_at=self._parse_utc(
                    row["updated_at_utc"],
                    field="updated_at_utc",
                ),
            )
        except UserLibraryError:
            raise
        except (TypeError, ValueError) as exc:
            raise UserSongDataError(
                f"Stored user-song data is invalid for row {database_id}."
            ) from exc

    @staticmethod
    def _validate_page_arguments(*, offset: int, limit: int) -> None:
        if type(offset) is not int:
            raise TypeError("offset must be an integer and not bool")
        if type(limit) is not int:
            raise TypeError("limit must be an integer and not bool")
        if offset < 0:
            raise ValueError("offset must not be negative")
        if limit <= 0:
            raise ValueError("limit must be a positive integer")

    def _require_initialized(self) -> None:
        if not self._initialized:
            raise UserLibrarySchemaError(
                "The user library repository must be initialized before use."
            )
        if not self._database_path.is_file():
            raise UserLibraryDatabaseError(
                "The initialized user library database is missing."
            )

    @contextmanager
    def _connect(
        self,
        *,
        create: bool = False,
        configure_journal: bool = True,
    ) -> Iterator[sqlite3.Connection]:
        if not create and not self._database_path.is_file():
            raise UserLibraryDatabaseError(
                "The user library database is missing."
            )
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(
                self._database_path,
                timeout=SQLITE_BUSY_TIMEOUT_MS / 1000,
                isolation_level=None,
            )
            connection.row_factory = sqlite3.Row
            connection.execute(
                f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}"
            )
            connection.execute("PRAGMA foreign_keys = ON")
            foreign_keys = connection.execute(
                "PRAGMA foreign_keys"
            ).fetchone()
            if foreign_keys is None or foreign_keys[0] != 1:
                raise UserLibraryDatabaseError(
                    "SQLite foreign-key enforcement could not be enabled."
                )
            if configure_journal:
                self._configure_journal_mode(connection)
            yield connection
        except UserLibraryError:
            raise
        except sqlite3.Error as exc:
            self._raise_sqlite_error(exc)
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _configure_journal_mode(connection: sqlite3.Connection) -> None:
        journal_mode = connection.execute(
            f"PRAGMA journal_mode = {SQLITE_JOURNAL_MODE}"
        ).fetchone()
        if (
            journal_mode is None
            or not isinstance(journal_mode[0], str)
            or journal_mode[0].casefold() != SQLITE_JOURNAL_MODE
        ):
            raise UserLibraryDatabaseError(
                "SQLite DELETE journal mode could not be enabled."
            )

    def _fetch_one(
        self,
        statement: str,
        parameters: tuple[object, ...] = (),
    ) -> sqlite3.Row | None:
        self._require_initialized()
        with self._connect() as connection:
            try:
                return connection.execute(statement, parameters).fetchone()
            except sqlite3.Error as exc:
                self._raise_sqlite_error(exc)

    def _fetch_all(
        self,
        statement: str,
        parameters: tuple[object, ...] = (),
    ) -> list[sqlite3.Row]:
        self._require_initialized()
        with self._connect() as connection:
            try:
                return connection.execute(statement, parameters).fetchall()
            except sqlite3.Error as exc:
                self._raise_sqlite_error(exc)

    def _write(
        self,
        operation: Callable[[sqlite3.Connection], _T],
        *,
        action: str,
    ) -> _T:
        self._require_initialized()
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                result = operation(connection)
                connection.commit()
                return result
            except UserLibraryError:
                if connection.in_transaction:
                    connection.rollback()
                raise
            except sqlite3.IntegrityError as exc:
                if connection.in_transaction:
                    connection.rollback()
                self._logger.exception("SQLite constraint failure while %s", action)
                raise UserSongDataError(
                    "The user-song change violated a database constraint."
                ) from exc
            except sqlite3.Error as exc:
                if connection.in_transaction:
                    connection.rollback()
                self._raise_sqlite_error(exc)
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    def _select_song(
        self,
        connection: sqlite3.Connection,
        public_id: str,
    ) -> UserSong | None:
        row = connection.execute(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            WHERE public_id = ?
            """,
            (public_id,),
        ).fetchone()
        return None if row is None else self._song_from_row(row)

    def _require_updated_song(
        self,
        connection: sqlite3.Connection,
        public_id: str,
    ) -> UserSong:
        song = self._select_song(connection, public_id)
        if song is None:
            raise UserLibraryDatabaseError(
                "The updated user song could not be restored."
            )
        return song

    @staticmethod
    def _pragma_integer(
        connection: sqlite3.Connection,
        name: str,
    ) -> int:
        row = connection.execute(f"PRAGMA {name}").fetchone()
        if row is None or type(row[0]) is not int:
            raise UserLibrarySchemaError(
                f"SQLite PRAGMA {name} returned an invalid value."
            )
        return row[0]

    @staticmethod
    def _application_objects(
        connection: sqlite3.Connection,
    ) -> tuple[tuple[str, str], ...]:
        rows = connection.execute(
            """
            SELECT type, name
            FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_%'
            ORDER BY type, name
            """
        ).fetchall()
        return tuple((str(row["type"]), str(row["name"])) for row in rows)

    def _validate_integrity(self, connection: sqlite3.Connection) -> None:
        try:
            rows = connection.execute("PRAGMA quick_check").fetchall()
        except sqlite3.Error as exc:
            self._raise_sqlite_error(exc)
        messages = tuple(
            row[0] for row in rows if isinstance(row[0], str)
        )
        if not messages:
            raise UserLibraryDatabaseCorruptError(
                "The user library database failed SQLite integrity checks."
            )
        nonsemantic_failures = tuple(
            message
            for message in messages
            if message != "ok"
            and not message.startswith(
                (
                    "CHECK constraint failed in user_songs",
                    "CHECK constraint failed in user_song_artwork",
                    "CHECK constraint failed in import_operations",
                )
            )
        )
        if nonsemantic_failures:
            raise UserLibraryDatabaseCorruptError(
                "The user library database failed SQLite integrity checks."
            )

    def _validate_schema(self, connection: sqlite3.Connection) -> None:
        table = connection.execute(
            """
            SELECT sql
            FROM sqlite_master
            WHERE type = 'table' AND name = ?
            """,
            (USER_SONGS_TABLE,),
        ).fetchone()
        if table is None or not isinstance(table["sql"], str):
            raise UserLibrarySchemaError(
                "The user library is missing the user_songs table."
            )
        columns = connection.execute(
            'PRAGMA table_info("user_songs")'
        ).fetchall()
        by_name = {str(row["name"]): row for row in columns}
        missing = sorted(set(USER_SONG_COLUMNS) - set(by_name))
        if missing:
            raise UserLibrarySchemaError(
                "The user_songs table is missing required columns: "
                f"{missing}."
            )
        incompatible_types = sorted(
            name
            for name, expected in USER_SONG_COLUMNS.items()
            if str(by_name[name]["type"]).upper() != expected
        )
        if incompatible_types:
            raise UserLibrarySchemaError(
                "The user_songs table has incompatible column types: "
                f"{incompatible_types}."
            )
        primary_keys = [
            row
            for row in columns
            if type(row["pk"]) is int and row["pk"] > 0
        ]
        if (
            len(primary_keys) != 1
            or primary_keys[0]["name"] != "id"
            or primary_keys[0]["pk"] != 1
            or str(primary_keys[0]["type"]).upper() != "INTEGER"
        ):
            raise UserLibrarySchemaError(
                "user_songs.id must be the single INTEGER PRIMARY KEY."
            )
        nullable = sorted(
            name
            for name in USER_SONG_NOT_NULL_COLUMNS
            if by_name[name]["notnull"] != 1
        )
        if nullable:
            raise UserLibrarySchemaError(
                "The user_songs table has nullable required columns: "
                f"{nullable}."
            )

        table_sql = table["sql"].casefold()
        missing_checks = sorted(
            name
            for name in USER_SONG_CHECK_CONSTRAINTS
            if name.casefold() not in table_sql
        )
        if missing_checks:
            raise UserLibrarySchemaError(
                "The user_songs table is missing required CHECK constraints: "
                f"{missing_checks}."
            )

        index_rows = connection.execute(
            'PRAGMA index_list("user_songs")'
        ).fetchall()
        index_by_name = {str(row["name"]): row for row in index_rows}
        for name, expected_columns in USER_SONG_INDEXES.items():
            index = index_by_name.get(name)
            if index is None or index["unique"] != 0:
                raise UserLibrarySchemaError(
                    f"The user library is missing required index {name}."
                )
            actual_columns = tuple(
                str(row["name"])
                for row in connection.execute(
                    f'PRAGMA index_info("{name}")'
                ).fetchall()
            )
            if actual_columns != expected_columns:
                raise UserLibrarySchemaError(
                    f"The user library index {name} is incompatible."
                )
        public_id_unique = False
        for index in index_rows:
            if index["unique"] != 1:
                continue
            name = str(index["name"])
            columns_for_index = tuple(
                str(row["name"])
                for row in connection.execute(
                    f'PRAGMA index_info("{name}")'
                ).fetchall()
            )
            if columns_for_index == ("public_id",):
                public_id_unique = True
                break
        if not public_id_unique:
            raise UserLibrarySchemaError(
                "user_songs.public_id must have a UNIQUE constraint."
            )

        try:
            json_probe = connection.execute(
                """
                SELECT
                    json_valid(?) AS is_valid,
                    json_type(?) AS value_type,
                    (SELECT COUNT(*) FROM json_each(?)) AS value_count
                """,
                ('["probe"]', '["probe"]', '["probe"]'),
            ).fetchone()
        except sqlite3.Error as exc:
            raise UserLibrarySchemaError(
                "The user library requires SQLite JSON functions."
            ) from exc
        if (
            json_probe is None
            or json_probe["is_valid"] != 1
            or json_probe["value_type"] != "array"
            or json_probe["value_count"] != 1
        ):
            raise UserLibrarySchemaError(
                "SQLite JSON functions returned incompatible results."
            )
        self._validate_check_semantics(connection)
        self._validate_v2_schema(connection)

    def _validate_v2_schema(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        artwork_indexes = self._validate_table_definition(
            connection,
            table_name=USER_SONG_ARTWORK_TABLE,
            expected_columns=USER_SONG_ARTWORK_COLUMNS,
            not_null_columns=USER_SONG_ARTWORK_NOT_NULL_COLUMNS,
            check_constraints=USER_SONG_ARTWORK_CHECK_CONSTRAINTS,
            primary_key="id",
            expected_indexes=USER_SONG_ARTWORK_INDEXES,
        )
        artwork_user_song_unique = False
        for index in artwork_indexes:
            if index["unique"] != 1:
                continue
            index_name = str(index["name"])
            columns = tuple(
                str(row["name"])
                for row in connection.execute(
                    f'PRAGMA index_info("{index_name}")'
                ).fetchall()
            )
            if columns == ("user_song_id",):
                artwork_user_song_unique = True
                break
        if not artwork_user_song_unique:
            raise UserLibrarySchemaError(
                "user_song_artwork.user_song_id must be UNIQUE."
            )

        foreign_keys = connection.execute(
            'PRAGMA foreign_key_list("user_song_artwork")'
        ).fetchall()
        has_required_foreign_key = any(
            str(row["table"]) == USER_SONGS_TABLE
            and str(row["from"]) == "user_song_id"
            and str(row["to"]) == "id"
            and str(row["on_delete"]).upper() == "CASCADE"
            for row in foreign_keys
        )
        if not has_required_foreign_key:
            raise UserLibrarySchemaError(
                "user_song_artwork is missing its cascading song foreign key."
            )

        self._validate_table_definition(
            connection,
            table_name=IMPORT_OPERATIONS_TABLE,
            expected_columns=IMPORT_OPERATION_COLUMNS,
            not_null_columns=IMPORT_OPERATION_NOT_NULL_COLUMNS,
            check_constraints=IMPORT_OPERATION_CHECK_CONSTRAINTS,
            primary_key="operation_id",
            expected_indexes=IMPORT_OPERATION_INDEXES,
        )
        self._validate_v2_check_semantics(connection)

    def _validate_v2_check_semantics(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        probe = sqlite3.connect(":memory:", isolation_level=None)
        try:
            connection.backup(probe)
            self._validate_v2_check_semantics_in_copy(probe)
        except sqlite3.Error as exc:
            raise UserLibrarySchemaError(
                "The schema-v2 CHECK constraints could not be validated."
            ) from exc
        finally:
            probe.close()

    def _validate_v2_check_semantics_in_copy(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        root_savepoint = "user_v2_schema_probe"
        connection.execute(f"SAVEPOINT {root_savepoint}")
        try:
            cursor = connection.execute(
                """
                INSERT INTO user_songs (
                    public_id, storage_mode, reference_path,
                    managed_relative_path, original_path,
                    canonical_location_key, title, artists_json, album,
                    duration_ms, bitrate_bps, sample_rate_hz, channels,
                    availability, file_size, file_mtime_ns,
                    fingerprint_algorithm, fingerprint_value,
                    imported_at_utc, updated_at_utc
                ) VALUES (
                    'ffffffff-ffff-4fff-8fff-ffffffffffff',
                    'reference', 'C:\\v2-schema-probe.mp3',
                    NULL, NULL, 'reference:c:/v2-schema-probe.mp3',
                    'V2 schema probe', '["Probe"]', NULL,
                    1, NULL, NULL, NULL, 'available', 0, 0, NULL, NULL,
                    '2000-01-01T00:00:00.000000Z',
                    '2000-01-01T00:00:00.000000Z'
                )
                """
            )
            user_song_id = cursor.lastrowid
            artwork_base: tuple[object, ...] = (
                user_song_id,
                "artwork/probe.jpg",
                "image/jpeg",
                1,
                "a" * 64,
                "2000-01-01T00:00:00.000000Z",
            )
            artwork_invalid = (
                (1, "../escape.jpg"),
                (2, "image/gif"),
                (3, 0),
                (4, "ABC"),
                (5, ""),
            )
            for index, (position, value) in enumerate(artwork_invalid):
                candidate = list(artwork_base)
                candidate[position] = value
                self._require_constraint_rejection(
                    connection,
                    """
                    INSERT INTO user_song_artwork (
                        user_song_id, relative_path, mime_type,
                        byte_size, sha256, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    tuple(candidate),
                    savepoint=f"artwork_v2_probe_{index}",
                    table_name=USER_SONG_ARTWORK_TABLE,
                )

            operation_base: tuple[object, ...] = (
                "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
                "managed",
                "PREPARING",
                ".staging/probe.audio.tmp",
                None,
                "audio/probe.mp3",
                None,
                "2000-01-01T00:00:00.000000Z",
                "2000-01-01T00:00:00.000000Z",
            )
            operation_invalid = (
                (0, "zzzzzzzz-zzzz-4zzz-8zzz-zzzzzzzzzzzz"),
                (1, "zzzzzzzz-zzzz-4zzz-8zzz-zzzzzzzzzzzz"),
                (2, "unknown"),
                (3, "UNKNOWN"),
                (4, "../escape.tmp"),
                (7, "artwork/unpaired.jpg"),
                (8, ""),
            )
            for index, (position, value) in enumerate(operation_invalid):
                candidate = list(operation_base)
                candidate[position] = value
                self._require_constraint_rejection(
                    connection,
                    """
                    INSERT INTO import_operations (
                        operation_id, public_id, storage_mode, state,
                        staging_audio_relative_path,
                        staging_artwork_relative_path,
                        final_audio_relative_path,
                        final_artwork_relative_path,
                        created_at_utc, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    tuple(candidate),
                    savepoint=f"operation_v2_probe_{index}",
                    table_name=IMPORT_OPERATIONS_TABLE,
                )
        except sqlite3.Error as exc:
            raise UserLibrarySchemaError(
                "The schema-v2 CHECK constraints could not be validated."
            ) from exc
        finally:
            connection.execute(f"ROLLBACK TO {root_savepoint}")
            connection.execute(f"RELEASE {root_savepoint}")

    @staticmethod
    def _require_constraint_rejection(
        connection: sqlite3.Connection,
        statement: str,
        parameters: tuple[object, ...],
        *,
        savepoint: str,
        table_name: str,
    ) -> None:
        connection.execute(f"SAVEPOINT {savepoint}")
        rejected = False
        try:
            connection.execute(statement, parameters)
        except sqlite3.IntegrityError:
            rejected = True
        finally:
            connection.execute(f"ROLLBACK TO {savepoint}")
            connection.execute(f"RELEASE {savepoint}")
        if not rejected:
            raise UserLibrarySchemaError(
                f"The {table_name} CHECK constraints do not enforce the "
                "required data semantics."
            )

    def _validate_table_definition(
        self,
        connection: sqlite3.Connection,
        *,
        table_name: str,
        expected_columns: dict[str, str],
        not_null_columns: frozenset[str],
        check_constraints: frozenset[str],
        primary_key: str,
        expected_indexes: dict[str, tuple[str, ...]],
    ) -> list[sqlite3.Row]:
        table = connection.execute(
            """
            SELECT sql
            FROM sqlite_master
            WHERE type = 'table' AND name = ?
            """,
            (table_name,),
        ).fetchone()
        if table is None or not isinstance(table["sql"], str):
            raise UserLibrarySchemaError(
                f"The user library is missing the {table_name} table."
            )
        columns = connection.execute(
            f'PRAGMA table_info("{table_name}")'
        ).fetchall()
        by_name = {str(row["name"]): row for row in columns}
        missing = sorted(set(expected_columns) - set(by_name))
        if missing:
            raise UserLibrarySchemaError(
                f"The {table_name} table is missing required columns: "
                f"{missing}."
            )
        incompatible = sorted(
            name
            for name, expected in expected_columns.items()
            if str(by_name[name]["type"]).upper() != expected
        )
        if incompatible:
            raise UserLibrarySchemaError(
                f"The {table_name} table has incompatible column types: "
                f"{incompatible}."
            )
        primary_keys = [
            row
            for row in columns
            if type(row["pk"]) is int and row["pk"] > 0
        ]
        if (
            len(primary_keys) != 1
            or str(primary_keys[0]["name"]) != primary_key
            or primary_keys[0]["pk"] != 1
        ):
            raise UserLibrarySchemaError(
                f"{table_name}.{primary_key} must be the single primary key."
            )
        nullable = sorted(
            name
            for name in not_null_columns
            if by_name[name]["notnull"] != 1
        )
        if nullable:
            raise UserLibrarySchemaError(
                f"The {table_name} table has nullable required columns: "
                f"{nullable}."
            )
        table_sql = table["sql"].casefold()
        missing_checks = sorted(
            name
            for name in check_constraints
            if name.casefold() not in table_sql
        )
        if missing_checks:
            raise UserLibrarySchemaError(
                f"The {table_name} table is missing required CHECK "
                f"constraints: {missing_checks}."
            )

        index_rows = connection.execute(
            f'PRAGMA index_list("{table_name}")'
        ).fetchall()
        index_by_name = {str(row["name"]): row for row in index_rows}
        for name, expected_index_columns in expected_indexes.items():
            index = index_by_name.get(name)
            if index is None or index["unique"] != 0:
                raise UserLibrarySchemaError(
                    f"The user library is missing required index {name}."
                )
            actual_columns = tuple(
                str(row["name"])
                for row in connection.execute(
                    f'PRAGMA index_info("{name}")'
                ).fetchall()
            )
            if actual_columns != expected_index_columns:
                raise UserLibrarySchemaError(
                    f"The user library index {name} is incompatible."
                )
        return index_rows

    def _validate_check_semantics(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        columns = (
            "public_id",
            "storage_mode",
            "reference_path",
            "managed_relative_path",
            "original_path",
            "canonical_location_key",
            "title",
            "artists_json",
            "album",
            "duration_ms",
            "bitrate_bps",
            "sample_rate_hz",
            "channels",
            "availability",
            "file_size",
            "file_mtime_ns",
            "fingerprint_algorithm",
            "fingerprint_value",
            "imported_at_utc",
            "updated_at_utc",
        )
        base = {
            "public_id": "00000000-0000-4000-8000-000000000001",
            "storage_mode": "reference",
            "reference_path": r"C:\schema-probe.mp3",
            "managed_relative_path": None,
            "original_path": None,
            "canonical_location_key": "reference:c:/schema-probe.mp3",
            "title": "Schema probe",
            "artists_json": '["Probe"]',
            "album": None,
            "duration_ms": 1,
            "bitrate_bps": None,
            "sample_rate_hz": None,
            "channels": None,
            "availability": "available",
            "file_size": 0,
            "file_mtime_ns": 0,
            "fingerprint_algorithm": None,
            "fingerprint_value": None,
            "imported_at_utc": "2000-01-01T00:00:00.000000Z",
            "updated_at_utc": "2000-01-01T00:00:00.000000Z",
        }
        invalid_overrides = (
            {"public_id": "INVALID"},
            {"storage_mode": "unknown"},
            {"managed_relative_path": "also-present.mp3"},
            {
                "storage_mode": "managed",
                "reference_path": None,
                "managed_relative_path": None,
            },
            {"original_path": ""},
            {"canonical_location_key": ""},
            {"title": " "},
            {"artists_json": "{}"},
            {"album": ""},
            {"duration_ms": 0},
            {"bitrate_bps": 0},
            {"sample_rate_hz": 0},
            {"channels": 0},
            {"availability": "unknown"},
            {"file_size": -1},
            {"file_mtime_ns": -1},
            {"fingerprint_algorithm": "sha256"},
            {
                "fingerprint_algorithm": "SHA256",
                "fingerprint_value": "value",
            },
            {"imported_at_utc": ""},
        )
        placeholders = ", ".join("?" for unused in columns)
        statement = (
            f"INSERT INTO user_songs ({', '.join(columns)}) "
            f"VALUES ({placeholders})"
        )
        for index, overrides in enumerate(invalid_overrides):
            values = {**base, **overrides}
            values["public_id"] = overrides.get(
                "public_id",
                f"00000000-0000-4000-8000-{index + 2:012d}",
            )
            savepoint = f"user_schema_probe_{index}"
            connection.execute(f"SAVEPOINT {savepoint}")
            rejected = False
            try:
                connection.execute(
                    statement,
                    tuple(values[column] for column in columns),
                )
            except sqlite3.IntegrityError:
                rejected = True
            finally:
                connection.execute(f"ROLLBACK TO {savepoint}")
                connection.execute(f"RELEASE {savepoint}")
            if not rejected:
                raise UserLibrarySchemaError(
                    "The user_songs CHECK constraints do not enforce the "
                    "required data semantics."
                )

    def _validate_persisted_rows(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        rows = connection.execute(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM user_songs
            ORDER BY id ASC
            """
        )
        for row in rows:
            self._song_from_row(row)
        artwork_rows = connection.execute(
            f"""
            SELECT {_ARTWORK_SELECT_COLUMNS}
            FROM user_song_artwork AS artwork
            JOIN user_songs AS song ON song.id = artwork.user_song_id
            ORDER BY artwork.id ASC
            """
        )
        for row in artwork_rows:
            artwork = self._artwork_from_row(row)
            self._resolve_managed_path(artwork.relative_path)

    def _raise_sqlite_error(self, error: sqlite3.Error) -> NoReturn:
        message = str(error).casefold()
        self._logger.error(
            "SQLite user-library operation failed",
            exc_info=(type(error), error, error.__traceback__),
        )
        if "locked" in message or "busy" in message:
            raise UserLibraryDatabaseBusyError(
                "The user library database is busy."
            ) from error
        if any(marker in message for marker in _CORRUPTION_MESSAGES):
            raise UserLibraryDatabaseCorruptError(
                "The user library database is invalid or corrupt."
            ) from error
        if any(marker in message for marker in _SCHEMA_MESSAGES):
            raise UserLibrarySchemaError(
                "The user library database schema is incompatible."
            ) from error
        raise UserLibraryDatabaseError(
            "The user library database operation failed."
        ) from error
