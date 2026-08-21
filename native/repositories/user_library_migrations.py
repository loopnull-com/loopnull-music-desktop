from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from native.core.errors import (
    UserLibraryMigrationError,
    UserLibraryVersionTooNewError,
)

# ASCII "LNUL". This non-zero value identifies only the writable LoopNull
# user-library database and is intentionally unrelated to user-state storage.
USER_LIBRARY_APPLICATION_ID: Final = 0x4C4E554C
USER_LIBRARY_SCHEMA_VERSION: Final = 2
USER_SONGS_TABLE: Final = "user_songs"
USER_SONG_ARTWORK_TABLE: Final = "user_song_artwork"
IMPORT_OPERATIONS_TABLE: Final = "import_operations"

USER_SONG_COLUMNS: Final = {
    "id": "INTEGER",
    "public_id": "TEXT",
    "storage_mode": "TEXT",
    "reference_path": "TEXT",
    "managed_relative_path": "TEXT",
    "original_path": "TEXT",
    "canonical_location_key": "TEXT",
    "title": "TEXT",
    "artists_json": "TEXT",
    "album": "TEXT",
    "duration_ms": "INTEGER",
    "bitrate_bps": "INTEGER",
    "sample_rate_hz": "INTEGER",
    "channels": "INTEGER",
    "availability": "TEXT",
    "file_size": "INTEGER",
    "file_mtime_ns": "INTEGER",
    "fingerprint_algorithm": "TEXT",
    "fingerprint_value": "TEXT",
    "imported_at_utc": "TEXT",
    "updated_at_utc": "TEXT",
}

USER_SONG_NOT_NULL_COLUMNS: Final = frozenset(
    {
        "public_id",
        "storage_mode",
        "canonical_location_key",
        "title",
        "artists_json",
        "duration_ms",
        "availability",
        "file_size",
        "file_mtime_ns",
        "imported_at_utc",
        "updated_at_utc",
    }
)

USER_SONG_INDEXES: Final = {
    "idx_user_songs_location_key": ("canonical_location_key",),
    "idx_user_songs_fingerprint": (
        "fingerprint_algorithm",
        "fingerprint_value",
    ),
    "idx_user_songs_storage_mode": ("storage_mode",),
    "idx_user_songs_availability": ("availability",),
    "idx_user_songs_imported_at": ("imported_at_utc",),
}

USER_SONG_CHECK_CONSTRAINTS: Final = frozenset(
    {
        "ck_user_songs_public_id",
        "ck_user_songs_location",
        "ck_user_songs_original_path",
        "ck_user_songs_canonical_key",
        "ck_user_songs_title",
        "ck_user_songs_artists_json",
        "ck_user_songs_album",
        "ck_user_songs_duration",
        "ck_user_songs_bitrate",
        "ck_user_songs_sample_rate",
        "ck_user_songs_channels",
        "ck_user_songs_availability",
        "ck_user_songs_file_size",
        "ck_user_songs_file_mtime",
        "ck_user_songs_fingerprint_pair",
        "ck_user_songs_fingerprint_text",
        "ck_user_songs_timestamps",
    }
)

CREATE_USER_SONGS_TABLE_SQL: Final = """
CREATE TABLE user_songs (
    id INTEGER PRIMARY KEY,
    public_id TEXT NOT NULL
        CONSTRAINT uq_user_songs_public_id UNIQUE
        CONSTRAINT ck_user_songs_public_id
            CHECK (
                length(public_id) = 36
                AND public_id = lower(public_id)
                AND substr(public_id, 9, 1) = '-'
                AND substr(public_id, 14, 1) = '-'
                AND substr(public_id, 19, 1) = '-'
                AND substr(public_id, 24, 1) = '-'
            ),
    storage_mode TEXT NOT NULL,
    reference_path TEXT,
    managed_relative_path TEXT,
    original_path TEXT,
    canonical_location_key TEXT NOT NULL,
    title TEXT NOT NULL,
    artists_json TEXT NOT NULL,
    album TEXT,
    duration_ms INTEGER NOT NULL,
    bitrate_bps INTEGER,
    sample_rate_hz INTEGER,
    channels INTEGER,
    availability TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    file_mtime_ns INTEGER NOT NULL,
    fingerprint_algorithm TEXT,
    fingerprint_value TEXT,
    imported_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    CONSTRAINT ck_user_songs_location CHECK (
        (
            storage_mode = 'reference'
            AND reference_path IS NOT NULL
            AND length(trim(reference_path)) > 0
            AND managed_relative_path IS NULL
        )
        OR
        (
            storage_mode = 'managed'
            AND managed_relative_path IS NOT NULL
            AND length(trim(managed_relative_path)) > 0
            AND reference_path IS NULL
        )
    ),
    CONSTRAINT ck_user_songs_original_path CHECK (
        original_path IS NULL OR length(trim(original_path)) > 0
    ),
    CONSTRAINT ck_user_songs_canonical_key CHECK (
        length(trim(canonical_location_key)) > 0
    ),
    CONSTRAINT ck_user_songs_title CHECK (length(trim(title)) > 0),
    CONSTRAINT ck_user_songs_artists_json CHECK (
        json_valid(artists_json) = 1
        AND json_type(artists_json) = 'array'
    ),
    CONSTRAINT ck_user_songs_album CHECK (
        album IS NULL OR length(trim(album)) > 0
    ),
    CONSTRAINT ck_user_songs_duration CHECK (duration_ms > 0),
    CONSTRAINT ck_user_songs_bitrate CHECK (
        bitrate_bps IS NULL OR bitrate_bps > 0
    ),
    CONSTRAINT ck_user_songs_sample_rate CHECK (
        sample_rate_hz IS NULL OR sample_rate_hz > 0
    ),
    CONSTRAINT ck_user_songs_channels CHECK (
        channels IS NULL OR channels > 0
    ),
    CONSTRAINT ck_user_songs_availability CHECK (
        availability IN ('available', 'missing_file')
    ),
    CONSTRAINT ck_user_songs_file_size CHECK (file_size >= 0),
    CONSTRAINT ck_user_songs_file_mtime CHECK (file_mtime_ns >= 0),
    CONSTRAINT ck_user_songs_fingerprint_pair CHECK (
        (fingerprint_algorithm IS NULL AND fingerprint_value IS NULL)
        OR
        (fingerprint_algorithm IS NOT NULL AND fingerprint_value IS NOT NULL)
    ),
    CONSTRAINT ck_user_songs_fingerprint_text CHECK (
        fingerprint_algorithm IS NULL
        OR (
            length(trim(fingerprint_algorithm)) > 0
            AND fingerprint_algorithm = lower(fingerprint_algorithm)
            AND length(trim(fingerprint_value)) > 0
        )
    ),
    CONSTRAINT ck_user_songs_timestamps CHECK (
        length(trim(imported_at_utc)) > 0
        AND length(trim(updated_at_utc)) > 0
    )
)
"""

CREATE_USER_SONG_INDEX_SQL: Final = tuple(
    f"CREATE INDEX {name} ON user_songs ({', '.join(columns)})"
    for name, columns in USER_SONG_INDEXES.items()
)

USER_SONG_ARTWORK_COLUMNS: Final = {
    "id": "INTEGER",
    "user_song_id": "INTEGER",
    "relative_path": "TEXT",
    "mime_type": "TEXT",
    "byte_size": "INTEGER",
    "sha256": "TEXT",
    "created_at_utc": "TEXT",
}

USER_SONG_ARTWORK_NOT_NULL_COLUMNS: Final = frozenset(
    {
        "user_song_id",
        "relative_path",
        "mime_type",
        "byte_size",
        "sha256",
        "created_at_utc",
    }
)

USER_SONG_ARTWORK_INDEXES: Final = {
    "idx_user_song_artwork_relative_path": ("relative_path",),
}

USER_SONG_ARTWORK_CHECK_CONSTRAINTS: Final = frozenset(
    {
        "ck_user_song_artwork_relative_path",
        "ck_user_song_artwork_mime_type",
        "ck_user_song_artwork_byte_size",
        "ck_user_song_artwork_sha256",
        "ck_user_song_artwork_created_at",
    }
)

CREATE_USER_SONG_ARTWORK_TABLE_SQL: Final = """
CREATE TABLE user_song_artwork (
    id INTEGER PRIMARY KEY,
    user_song_id INTEGER NOT NULL
        CONSTRAINT uq_user_song_artwork_user_song_id UNIQUE,
    relative_path TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    created_at_utc TEXT NOT NULL,
    CONSTRAINT fk_user_song_artwork_user_song
        FOREIGN KEY (user_song_id)
        REFERENCES user_songs(id)
        ON DELETE CASCADE,
    CONSTRAINT ck_user_song_artwork_relative_path CHECK (
        relative_path = trim(relative_path)
        AND length(relative_path) > 0
        AND substr(relative_path, 1, 8) = 'artwork/'
        AND instr(relative_path, '\\') = 0
        AND instr(relative_path, ':') = 0
        AND instr(relative_path, '//') = 0
        AND substr(relative_path, -1, 1) <> '/'
        AND instr('/' || relative_path || '/', '/../') = 0
        AND instr('/' || relative_path || '/', '/./') = 0
    ),
    CONSTRAINT ck_user_song_artwork_mime_type CHECK (
        mime_type IN ('image/jpeg', 'image/png')
    ),
    CONSTRAINT ck_user_song_artwork_byte_size CHECK (byte_size > 0),
    CONSTRAINT ck_user_song_artwork_sha256 CHECK (
        length(sha256) = 64
        AND sha256 = lower(sha256)
        AND sha256 NOT GLOB '*[^0-9a-f]*'
    ),
    CONSTRAINT ck_user_song_artwork_created_at CHECK (
        length(trim(created_at_utc)) > 0
    )
)
"""

CREATE_USER_SONG_ARTWORK_INDEX_SQL: Final = tuple(
    f"CREATE INDEX {name} ON user_song_artwork ({', '.join(columns)})"
    for name, columns in USER_SONG_ARTWORK_INDEXES.items()
)

IMPORT_OPERATION_COLUMNS: Final = {
    "operation_id": "TEXT",
    "public_id": "TEXT",
    "storage_mode": "TEXT",
    "state": "TEXT",
    "staging_audio_relative_path": "TEXT",
    "staging_artwork_relative_path": "TEXT",
    "final_audio_relative_path": "TEXT",
    "final_artwork_relative_path": "TEXT",
    "created_at_utc": "TEXT",
    "updated_at_utc": "TEXT",
}

IMPORT_OPERATION_NOT_NULL_COLUMNS: Final = frozenset(
    {
        "operation_id",
        "public_id",
        "storage_mode",
        "state",
        "created_at_utc",
        "updated_at_utc",
    }
)

IMPORT_OPERATION_INDEXES: Final = {
    "idx_import_operations_public_id": ("public_id",),
    "idx_import_operations_state": ("state",),
}

IMPORT_OPERATION_CHECK_CONSTRAINTS: Final = frozenset(
    {
        "ck_import_operations_operation_id",
        "ck_import_operations_public_id",
        "ck_import_operations_storage_paths",
        "ck_import_operations_state",
        "ck_import_operations_artwork_pair",
        "ck_import_operations_staging_audio_path",
        "ck_import_operations_staging_artwork_path",
        "ck_import_operations_final_audio_path",
        "ck_import_operations_final_artwork_path",
        "ck_import_operations_timestamps",
    }
)

_SAFE_OPERATION_PATH_CHECK: Final = """
    (
        {column} IS NULL
        OR (
            {column} = trim({column})
            AND length({column}) > 0
            AND substr({column}, 1, 1) <> '/'
            AND instr({column}, '\\') = 0
            AND instr({column}, ':') = 0
            AND instr({column}, '//') = 0
            AND substr({column}, -1, 1) <> '/'
            AND instr('/' || {column} || '/', '/../') = 0
            AND instr('/' || {column} || '/', '/./') = 0
        )
    )
"""

CREATE_IMPORT_OPERATIONS_TABLE_SQL: Final = """
CREATE TABLE import_operations (
    operation_id TEXT PRIMARY KEY NOT NULL,
    public_id TEXT NOT NULL,
    storage_mode TEXT NOT NULL,
    state TEXT NOT NULL,
    staging_audio_relative_path TEXT,
    staging_artwork_relative_path TEXT,
    final_audio_relative_path TEXT,
    final_artwork_relative_path TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    CONSTRAINT ck_import_operations_operation_id CHECK (
        length(operation_id) = 36
        AND operation_id = lower(operation_id)
        AND substr(operation_id, 9, 1) = '-'
        AND substr(operation_id, 14, 1) = '-'
        AND substr(operation_id, 19, 1) = '-'
        AND substr(operation_id, 24, 1) = '-'
        AND replace(operation_id, '-', '')
            NOT GLOB '*[^0-9a-f]*'
    ),
    CONSTRAINT ck_import_operations_public_id CHECK (
        length(public_id) = 36
        AND public_id = lower(public_id)
        AND substr(public_id, 9, 1) = '-'
        AND substr(public_id, 14, 1) = '-'
        AND substr(public_id, 19, 1) = '-'
        AND substr(public_id, 24, 1) = '-'
        AND replace(public_id, '-', '')
            NOT GLOB '*[^0-9a-f]*'
    ),
    CONSTRAINT ck_import_operations_storage_paths CHECK (
        (
            storage_mode = 'reference'
            AND staging_audio_relative_path IS NULL
            AND final_audio_relative_path IS NULL
        )
        OR
        (
            storage_mode = 'managed'
            AND staging_audio_relative_path IS NOT NULL
            AND final_audio_relative_path IS NOT NULL
        )
    ),
    CONSTRAINT ck_import_operations_state CHECK (
        state IN ('PREPARING', 'STAGED', 'FILES_COMMITTED')
    ),
    CONSTRAINT ck_import_operations_artwork_pair CHECK (
        (staging_artwork_relative_path IS NULL)
        = (final_artwork_relative_path IS NULL)
    ),
    CONSTRAINT ck_import_operations_staging_audio_path CHECK (
        {staging_audio_check}
        AND (
            staging_audio_relative_path IS NULL
            OR substr(staging_audio_relative_path, 1, 9) = '.staging/'
        )
    ),
    CONSTRAINT ck_import_operations_staging_artwork_path CHECK (
        {staging_artwork_check}
        AND (
            staging_artwork_relative_path IS NULL
            OR substr(staging_artwork_relative_path, 1, 9) = '.staging/'
        )
    ),
    CONSTRAINT ck_import_operations_final_audio_path CHECK (
        {final_audio_check}
        AND (
            final_audio_relative_path IS NULL
            OR substr(final_audio_relative_path, 1, 6) = 'audio/'
        )
    ),
    CONSTRAINT ck_import_operations_final_artwork_path CHECK (
        {final_artwork_check}
        AND (
            final_artwork_relative_path IS NULL
            OR substr(final_artwork_relative_path, 1, 8) = 'artwork/'
        )
    ),
    CONSTRAINT ck_import_operations_timestamps CHECK (
        length(trim(created_at_utc)) > 0
        AND length(trim(updated_at_utc)) > 0
    )
)
""".format(
    staging_audio_check=_SAFE_OPERATION_PATH_CHECK.format(
        column="staging_audio_relative_path"
    ),
    staging_artwork_check=_SAFE_OPERATION_PATH_CHECK.format(
        column="staging_artwork_relative_path"
    ),
    final_audio_check=_SAFE_OPERATION_PATH_CHECK.format(
        column="final_audio_relative_path"
    ),
    final_artwork_check=_SAFE_OPERATION_PATH_CHECK.format(
        column="final_artwork_relative_path"
    ),
)

CREATE_IMPORT_OPERATION_INDEX_SQL: Final = tuple(
    f"CREATE INDEX {name} ON import_operations ({', '.join(columns)})"
    for name, columns in IMPORT_OPERATION_INDEXES.items()
)


def migrate_0_to_1(connection: sqlite3.Connection) -> None:
    connection.execute(
        f"PRAGMA application_id = {USER_LIBRARY_APPLICATION_ID}"
    )
    connection.execute(CREATE_USER_SONGS_TABLE_SQL)
    for statement in CREATE_USER_SONG_INDEX_SQL:
        connection.execute(statement)


def migrate_1_to_2(connection: sqlite3.Connection) -> None:
    connection.execute(CREATE_USER_SONG_ARTWORK_TABLE_SQL)
    for statement in CREATE_USER_SONG_ARTWORK_INDEX_SQL:
        connection.execute(statement)
    connection.execute(CREATE_IMPORT_OPERATIONS_TABLE_SQL)
    for statement in CREATE_IMPORT_OPERATION_INDEX_SQL:
        connection.execute(statement)


MigrationFunction = Callable[[sqlite3.Connection], None]


@dataclass(frozen=True, slots=True)
class UserLibraryMigration:
    from_version: int
    to_version: int
    apply: MigrationFunction

    def __post_init__(self) -> None:
        if self.from_version < 0:
            raise ValueError("from_version must not be negative")
        if self.to_version != self.from_version + 1:
            raise ValueError("a migration must advance exactly one version")
        if not callable(self.apply):
            raise TypeError("migration apply must be callable")


USER_LIBRARY_MIGRATIONS: Final = {
    0: UserLibraryMigration(0, 1, migrate_0_to_1),
    1: UserLibraryMigration(1, 2, migrate_1_to_2),
}


def run_user_library_migrations(
    connection: sqlite3.Connection,
    *,
    current_version: int,
    target_version: int = USER_LIBRARY_SCHEMA_VERSION,
    migrations: Mapping[int, UserLibraryMigration] = USER_LIBRARY_MIGRATIONS,
) -> None:
    if type(current_version) is not int or current_version < 0:
        raise ValueError("current_version must be a non-negative integer")
    if type(target_version) is not int or target_version < 0:
        raise ValueError("target_version must be a non-negative integer")
    if current_version > target_version:
        raise UserLibraryVersionTooNewError(
            "The user library database was created by a newer application."
        )

    version = current_version
    while version < target_version:
        migration = migrations.get(version)
        if (
            migration is None
            or migration.from_version != version
            or migration.to_version != version + 1
        ):
            raise UserLibraryMigrationError(
                f"No valid user-library migration exists from version {version}."
            )
        try:
            connection.execute("BEGIN IMMEDIATE")
            migration.apply(connection)
            connection.execute(
                f"PRAGMA user_version = {migration.to_version}"
            )
            connection.commit()
        except Exception as exc:
            if connection.in_transaction:
                connection.rollback()
            raise UserLibraryMigrationError(
                "User library migration "
                f"{migration.from_version} to {migration.to_version} failed."
            ) from exc
        version = migration.to_version
