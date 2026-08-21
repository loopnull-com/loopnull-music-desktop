from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from typing import Final

from native.core.errors import (
    UserStateMigrationError,
    UserStateVersionTooNewError,
)

USER_STATE_APPLICATION_ID_ASCII: Final = "LNST"
USER_STATE_APPLICATION_ID: Final = int.from_bytes(
    USER_STATE_APPLICATION_ID_ASCII.encode("ascii"),
    byteorder="big",
)
CURRENT_SCHEMA_VERSION: Final = 4

MigrationFunction = Callable[[sqlite3.Connection], None]


def migrate_to_v1(connection: sqlite3.Connection) -> None:
    """Claim an empty SQLite database without creating business tables."""

    connection.execute(
        f"PRAGMA application_id = {USER_STATE_APPLICATION_ID}"
    )


def migrate_to_v2(connection: sqlite3.Connection) -> None:
    """Create the durable favorites and per-track playback state."""

    connection.execute(
        """
        CREATE TABLE favorites (
            favorite_id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_key TEXT NOT NULL UNIQUE,
            favorited_at_utc TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE track_play_stats (
            track_key TEXT PRIMARY KEY NOT NULL,
            last_played_at_utc TEXT NOT NULL,
            last_played_order INTEGER NOT NULL UNIQUE
                CHECK (last_played_order > 0),
            play_count INTEGER NOT NULL DEFAULT 0
                CHECK (play_count >= 0),
            last_counted_at_utc TEXT
        )
        """
    )


def migrate_to_v3(connection: sqlite3.Connection) -> None:
    """Create the atomic durable playback-session snapshot tables."""

    connection.execute(
        """
        CREATE TABLE playback_session (
            singleton_id INTEGER PRIMARY KEY
                CHECK (singleton_id = 1),
            playback_mode TEXT NOT NULL
                CHECK (length(trim(playback_mode)) > 0),
            volume_value REAL NOT NULL
                CHECK (
                    typeof(volume_value) IN ('real', 'integer')
                    AND volume_value >= 0.0
                    AND volume_value <= 1.0
                ),
            muted INTEGER NOT NULL
                CHECK (typeof(muted) = 'integer' AND muted IN (0, 1)),
            current_queue_position INTEGER
                CHECK (
                    current_queue_position IS NULL
                    OR (
                        typeof(current_queue_position) = 'integer'
                        AND current_queue_position >= 0
                    )
                ),
            current_track_key TEXT,
            position_ms INTEGER NOT NULL
                CHECK (
                    typeof(position_ms) = 'integer'
                    AND position_ms >= 0
                ),
            updated_at_utc TEXT NOT NULL
                CHECK (
                    length(updated_at_utc) = 27
                    AND substr(updated_at_utc, 1, 10)
                        GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
                    AND substr(updated_at_utc, 11, 9)
                        GLOB 'T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]'
                    AND substr(updated_at_utc, 20, 8)
                        GLOB '.[0-9][0-9][0-9][0-9][0-9][0-9]Z'
                )
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE playback_session_queue (
            queue_position INTEGER PRIMARY KEY
                CHECK (
                    typeof(queue_position) = 'integer'
                    AND queue_position >= 0
                ),
            track_key TEXT NOT NULL
        )
        """
    )


def migrate_to_v4(connection: sqlite3.Connection) -> None:
    """Create the singleton application-window restoration state."""

    connection.execute(
        """
        CREATE TABLE application_window_state (
            singleton_id INTEGER PRIMARY KEY
                CHECK (singleton_id = 1),
            normal_x INTEGER NOT NULL,
            normal_y INTEGER NOT NULL,
            normal_width INTEGER NOT NULL
                CHECK (normal_width > 0),
            normal_height INTEGER NOT NULL
                CHECK (normal_height > 0),
            is_maximized INTEGER NOT NULL
                CHECK (is_maximized IN (0, 1)),
            screen_name TEXT,
            last_view_key TEXT,
            updated_at_utc TEXT NOT NULL
        )
        """
    )


MIGRATIONS: Final[Mapping[int, MigrationFunction]] = {
    1: migrate_to_v1,
    2: migrate_to_v2,
    3: migrate_to_v3,
    4: migrate_to_v4,
}


def run_user_state_migrations(
    connection: sqlite3.Connection,
    *,
    current_version: int,
    target_version: int = CURRENT_SCHEMA_VERSION,
    migrations: Mapping[int, MigrationFunction] | None = None,
) -> None:
    """Run consecutive migrations, committing each version independently."""

    if type(current_version) is not int or current_version < 0:
        raise ValueError("current_version must be a non-negative integer")
    if type(target_version) is not int or target_version < 0:
        raise ValueError("target_version must be a non-negative integer")
    if current_version > target_version:
        raise UserStateVersionTooNewError(
            "The user-state database was created by a newer application."
        )

    registered = MIGRATIONS if migrations is None else migrations
    version = current_version
    while version < target_version:
        next_version = version + 1
        migration = registered.get(next_version)
        if migration is None or not callable(migration):
            raise UserStateMigrationError(
                "No valid user-state migration exists from version "
                f"{version} to {next_version}."
            )
        try:
            connection.execute("BEGIN IMMEDIATE")
            migration(connection)
            connection.execute(f"PRAGMA user_version = {next_version}")
            connection.commit()
        except Exception as exc:
            if connection.in_transaction:
                connection.rollback()
            raise UserStateMigrationError(
                "User-state migration "
                f"{version} to {next_version} failed."
            ) from exc
        version = next_version
