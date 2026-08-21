from __future__ import annotations

import logging
import math
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, NoReturn

from native.core.errors import (
    PersistentTrackRefError,
    TemporaryTrackRefPersistenceError,
    UserStateDatabaseBusyError,
    UserStateDatabaseCorruptError,
    UserStateDatabaseError,
    UserStateDatabaseIdentityError,
    UserStateDataError,
    UserStateError,
    UserStateRecordNotFoundError,
    UserStateSchemaError,
    UserStateVersionTooNewError,
)
from native.core.paths import PathLayout
from native.domain.media_identity import MediaSource, TrackRef
from native.domain.playback import PlaybackMode
from native.domain.user_state import (
    FavoriteRecord,
    PlaybackSessionSnapshot,
    TrackPlayStats,
)
from native.domain.user_library import normalize_public_id
from native.domain.window_state import (
    ApplicationWindowState,
    validate_last_view_key,
    validate_screen_name,
)

from .user_state_migrations import (
    CURRENT_SCHEMA_VERSION,
    USER_STATE_APPLICATION_ID,
    run_user_state_migrations,
)

SQLITE_BUSY_TIMEOUT_MS: Final = 2_500
SQLITE_JOURNAL_MODE: Final = "delete"
UTC_TIMESTAMP_FORMAT: Final = "%Y-%m-%dT%H:%M:%S.%fZ"
_V2_APPLICATION_OBJECTS: Final = (
    ("table", "favorites"),
    ("table", "track_play_stats"),
)
_V3_APPLICATION_OBJECTS: Final = (
    ("table", "favorites"),
    ("table", "playback_session"),
    ("table", "playback_session_queue"),
    ("table", "track_play_stats"),
)
_V4_APPLICATION_OBJECTS: Final = (
    ("table", "application_window_state"),
    ("table", "favorites"),
    ("table", "playback_session"),
    ("table", "playback_session_queue"),
    ("table", "track_play_stats"),
)
_CORRUPTION_MESSAGES: Final = (
    "file is not a database",
    "database disk image is malformed",
    "malformed database schema",
    "database corruption",
    "unsupported file format",
)


def format_utc_timestamp(value: datetime | None = None) -> str:
    """Return one fixed-width, locale-independent UTC timestamp."""

    active = datetime.now(UTC) if value is None else value
    if not isinstance(active, datetime):
        raise TypeError("value must be a datetime or None")
    if active.tzinfo is None or active.utcoffset() is None:
        raise ValueError("value must be timezone-aware")
    return active.astimezone(UTC).strftime(UTC_TIMESTAMP_FORMAT)


def normalize_utc_timestamp(value: str) -> str:
    """Validate the fixed durable UTC representation without coercion."""

    if not isinstance(value, str):
        raise TypeError("UTC timestamp must be a string")
    try:
        parsed = datetime.strptime(value, UTC_TIMESTAMP_FORMAT).replace(
            tzinfo=UTC
        )
    except ValueError as exc:
        raise ValueError(
            "UTC timestamp must use YYYY-MM-DDTHH:MM:SS.ffffffZ"
        ) from exc
    normalized = format_utc_timestamp(parsed)
    if normalized != value:
        raise ValueError(
            "UTC timestamp must use YYYY-MM-DDTHH:MM:SS.ffffffZ"
        )
    return value


def _effective_utc_timestamp(value: str | None) -> str:
    return format_utc_timestamp() if value is None else normalize_utc_timestamp(value)


def _validate_pagination(offset: int, limit: int) -> None:
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a non-negative integer")
    if type(limit) is not int or limit <= 0:
        raise ValueError("limit must be a positive integer")


def _validate_persistent_track_ref(track_ref: TrackRef) -> TrackRef:
    if track_ref.source is MediaSource.TEMPORARY:
        raise TemporaryTrackRefPersistenceError(
            "Temporary TrackRef values are session-scoped and cannot be "
            "stored as durable user state."
        )

    try:
        if track_ref.source is MediaSource.USER:
            canonical = TrackRef.user(normalize_public_id(track_ref.local_id))
        else:
            raise ValueError("TrackRef has an unsupported media source")
    except (TypeError, ValueError) as exc:
        raise PersistentTrackRefError(
            "TrackRef does not contain a canonical durable media identity."
        ) from exc

    if canonical != track_ref or canonical.canonical_key != track_ref.canonical_key:
        raise PersistentTrackRefError(
            "TrackRef does not contain a canonical durable media identity."
        )
    return track_ref


def encode_persistent_track_ref(track_ref: TrackRef) -> str:
    """Encode a canonical user-song identity for durable user state."""

    if not isinstance(track_ref, TrackRef):
        raise PersistentTrackRefError("track_ref must be a TrackRef")
    validated = _validate_persistent_track_ref(track_ref)
    canonical_key = validated.canonical_key
    try:
        parsed = TrackRef.parse(canonical_key)
    except (TypeError, ValueError) as exc:
        raise PersistentTrackRefError(
            "TrackRef could not be encoded as a canonical identity."
        ) from exc
    if parsed != validated or parsed.canonical_key != canonical_key:
        raise PersistentTrackRefError(
            "TrackRef could not be encoded as a canonical identity."
        )
    return canonical_key


def decode_persistent_track_ref(value: str) -> TrackRef:
    """Decode and validate a canonical durable user-song identity."""

    try:
        track_ref = TrackRef.parse(value)
    except (TypeError, ValueError) as exc:
        raise PersistentTrackRefError(
            "Stored TrackRef is not a valid canonical identity."
        ) from exc
    validated = _validate_persistent_track_ref(track_ref)
    if validated.canonical_key != value:
        raise PersistentTrackRefError(
            "Stored TrackRef is not a canonical identity."
        )
    return validated


class UserStateRepository:
    """Short-lived SQLite access for durable cross-source user state."""

    def __init__(
        self,
        layout: PathLayout,
        *,
        logger: logging.Logger | None = None,
    ) -> None:
        if not isinstance(layout, PathLayout):
            raise TypeError("layout must be a PathLayout")
        self._database_path = layout.user_state_db
        self._database_root = layout.database_root
        user_data_root = layout.user_data_root
        if not self._database_path.is_relative_to(self._database_root):
            raise UserStateDatabaseError(
                "The user-state database path is outside its database root."
            )
        if not self._database_root.is_relative_to(user_data_root):
            raise UserStateDatabaseError(
                "The user-state database root is outside user data."
            )
        if self._database_path == layout.user_library_database_file:
            raise UserStateDatabaseError(
                "The user-state and user-library databases must be separate."
            )
        self._logger = logger or logging.getLogger(__name__)
        self._initialized = False

    @property
    def database_path(self) -> Path:
        return self._database_path

    @property
    def initialized(self) -> bool:
        return self._initialized

    def initialize(self) -> None:
        """Create or validate user-state.db and migrate it when required."""

        self._initialized = False
        try:
            self._database_root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._logger.exception(
                "Could not create the user-state database directory"
            )
            raise UserStateDatabaseError(
                "The user-state database directory could not be prepared: "
                f"{self._database_root}."
            ) from exc

        with self._connect(create=True, configure_journal=False) as connection:
            self._validate_integrity(connection)
            application_id = self._pragma_integer(
                connection,
                "application_id",
            )
            user_version = self._pragma_integer(connection, "user_version")
            objects = self._application_objects(connection)
            self._validate_existing_identity(
                application_id=application_id,
                user_version=user_version,
                objects=objects,
            )

            self._configure_journal_mode(connection)
            if user_version < CURRENT_SCHEMA_VERSION:
                run_user_state_migrations(
                    connection,
                    current_version=user_version,
                )

            self._validate_current_database(connection)
            self._validate_integrity(connection)
        self._initialized = True

    def read_schema_version(self) -> int:
        self._require_initialized()
        with self._connect() as connection:
            self._validate_integrity(connection)
            return self._pragma_integer(connection, "user_version")

    def check_health(self) -> None:
        self._require_initialized()
        with self._connect() as connection:
            self._validate_integrity(connection)
            self._validate_current_database(connection)

    def add_favorite(
        self,
        track_ref: TrackRef,
        *,
        favorited_at_utc: str | None = None,
    ) -> bool:
        track_key = encode_persistent_track_ref(track_ref)
        timestamp = _effective_utc_timestamp(favorited_at_utc)
        with self._write_transaction() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO favorites (
                    track_key,
                    favorited_at_utc
                ) VALUES (?, ?)
                """,
                (track_key, timestamp),
            )
            return cursor.rowcount == 1

    def remove_favorite(self, track_ref: TrackRef) -> bool:
        track_key = encode_persistent_track_ref(track_ref)
        with self._write_transaction() as connection:
            cursor = connection.execute(
                "DELETE FROM favorites WHERE track_key = ?",
                (track_key,),
            )
            return cursor.rowcount == 1

    def is_favorite(self, track_ref: TrackRef) -> bool:
        track_key = encode_persistent_track_ref(track_ref)
        self._require_initialized()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM favorites WHERE track_key = ?",
                (track_key,),
            ).fetchone()
        return row is not None

    def get_favorite(self, track_ref: TrackRef) -> FavoriteRecord | None:
        track_key = encode_persistent_track_ref(track_ref)
        self._require_initialized()
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT favorite_id, track_key, favorited_at_utc
                FROM favorites
                WHERE track_key = ?
                """,
                (track_key,),
            ).fetchone()
        return None if row is None else self._favorite_from_row(row)

    def count_favorites(self) -> int:
        self._require_initialized()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM favorites"
            ).fetchone()
        if row is None or type(row["total"]) is not int or row["total"] < 0:
            raise UserStateDataError("Favorite count is invalid.")
        return row["total"]

    def list_favorites(
        self,
        offset: int,
        limit: int,
    ) -> list[FavoriteRecord]:
        _validate_pagination(offset, limit)
        self._require_initialized()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT favorite_id, track_key, favorited_at_utc
                FROM favorites
                ORDER BY favorite_id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._favorite_from_row(row) for row in rows]

    def record_playback_started(
        self,
        track_ref: TrackRef,
        *,
        played_at_utc: str | None = None,
    ) -> TrackPlayStats:
        track_key = encode_persistent_track_ref(track_ref)
        timestamp = _effective_utc_timestamp(played_at_utc)
        with self._write_transaction() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(MAX(last_played_order), 0) + 1 AS next_order
                FROM track_play_stats
                """
            ).fetchone()
            if (
                row is None
                or type(row["next_order"]) is not int
                or row["next_order"] <= 0
            ):
                raise UserStateDataError(
                    "The next recent-play order could not be allocated."
                )
            next_order = row["next_order"]
            connection.execute(
                """
                INSERT INTO track_play_stats (
                    track_key,
                    last_played_at_utc,
                    last_played_order,
                    play_count,
                    last_counted_at_utc
                ) VALUES (?, ?, ?, 0, NULL)
                ON CONFLICT(track_key) DO UPDATE SET
                    last_played_at_utc = excluded.last_played_at_utc,
                    last_played_order = excluded.last_played_order
                """,
                (track_key, timestamp, next_order),
            )
            stored = self._select_play_stats(connection, track_key)
            if stored is None:
                raise UserStateDataError(
                    "The recent-play row disappeared during its transaction."
                )
            return stored

    def increment_play_count(
        self,
        track_ref: TrackRef,
        *,
        counted_at_utc: str | None = None,
    ) -> TrackPlayStats:
        track_key = encode_persistent_track_ref(track_ref)
        timestamp = _effective_utc_timestamp(counted_at_utc)
        with self._write_transaction() as connection:
            cursor = connection.execute(
                """
                UPDATE track_play_stats
                SET play_count = play_count + 1,
                    last_counted_at_utc = ?
                WHERE track_key = ?
                """,
                (timestamp, track_key),
            )
            if cursor.rowcount != 1:
                raise UserStateRecordNotFoundError(
                    "Playback must be recorded before its count can increase."
                )
            stored = self._select_play_stats(connection, track_key)
            if stored is None:
                raise UserStateDataError(
                    "The play-stat row disappeared during its transaction."
                )
            return stored

    def get_play_stats(self, track_ref: TrackRef) -> TrackPlayStats | None:
        track_key = encode_persistent_track_ref(track_ref)
        self._require_initialized()
        with self._connect() as connection:
            return self._select_play_stats(connection, track_key)

    def count_recent_tracks(self) -> int:
        self._require_initialized()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM track_play_stats"
            ).fetchone()
        if row is None or type(row["total"]) is not int or row["total"] < 0:
            raise UserStateDataError("Recent-play count is invalid.")
        return row["total"]

    def list_recent_tracks(
        self,
        offset: int,
        limit: int,
    ) -> list[TrackPlayStats]:
        _validate_pagination(offset, limit)
        self._require_initialized()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    track_key,
                    last_played_at_utc,
                    last_played_order,
                    play_count,
                    last_counted_at_utc
                FROM track_play_stats
                ORDER BY last_played_order DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._play_stats_from_row(row) for row in rows]

    def save_playback_session(
        self,
        snapshot: PlaybackSessionSnapshot,
    ) -> None:
        """Atomically replace the complete durable playback-session snapshot."""

        if not isinstance(snapshot, PlaybackSessionSnapshot):
            raise TypeError("snapshot must be PlaybackSessionSnapshot")
        queue_keys = tuple(
            encode_persistent_track_ref(track_ref)
            for track_ref in snapshot.queue_track_refs
        )
        current_key = (
            None
            if snapshot.current_track_ref is None
            else encode_persistent_track_ref(snapshot.current_track_ref)
        )
        timestamp = normalize_utc_timestamp(snapshot.updated_at_utc)
        with self._write_transaction() as connection:
            connection.execute("DELETE FROM playback_session_queue")
            self._insert_playback_session_queue(connection, queue_keys)
            connection.execute(
                """
                INSERT INTO playback_session (
                    singleton_id,
                    playback_mode,
                    volume_value,
                    muted,
                    current_queue_position,
                    current_track_key,
                    position_ms,
                    updated_at_utc
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(singleton_id) DO UPDATE SET
                    playback_mode = excluded.playback_mode,
                    volume_value = excluded.volume_value,
                    muted = excluded.muted,
                    current_queue_position = excluded.current_queue_position,
                    current_track_key = excluded.current_track_key,
                    position_ms = excluded.position_ms,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    snapshot.playback_mode.value,
                    snapshot.volume,
                    int(snapshot.muted),
                    snapshot.current_queue_position,
                    current_key,
                    snapshot.position_ms,
                    timestamp,
                ),
            )

    @staticmethod
    def _insert_playback_session_queue(
        connection: sqlite3.Connection,
        queue_keys: tuple[str, ...],
    ) -> None:
        connection.executemany(
            """
            INSERT INTO playback_session_queue (queue_position, track_key)
            VALUES (?, ?)
            """,
            enumerate(queue_keys),
        )

    def load_playback_session(self) -> PlaybackSessionSnapshot | None:
        """Load one validated snapshot without resolving current media files."""

        self._require_initialized()
        with self._connect() as connection:
            session_rows = connection.execute(
                """
                SELECT
                    singleton_id,
                    playback_mode,
                    volume_value,
                    muted,
                    current_queue_position,
                    current_track_key,
                    position_ms,
                    updated_at_utc
                FROM playback_session
                ORDER BY singleton_id
                """
            ).fetchall()
            queue_rows = connection.execute(
                """
                SELECT queue_position, track_key
                FROM playback_session_queue
                ORDER BY queue_position
                """
            ).fetchall()

        if not session_rows:
            if queue_rows:
                raise UserStateDataError(
                    "Stored playback queue exists without its session row."
                )
            return None
        if len(session_rows) != 1:
            raise UserStateDataError(
                "Stored playback session must contain one singleton row."
            )
        row = session_rows[0]
        if row["singleton_id"] != 1:
            raise UserStateDataError(
                "Stored playback session singleton identity is invalid."
            )

        queue_refs: list[TrackRef] = []
        for expected_position, queue_row in enumerate(queue_rows):
            if queue_row["queue_position"] != expected_position:
                raise UserStateDataError(
                    "Stored playback queue positions are not contiguous."
                )
            queue_refs.append(
                self._decode_session_track_key(
                    queue_row["track_key"],
                    field="queue track_key",
                )
            )

        mode_value = row["playback_mode"]
        if not isinstance(mode_value, str) or not mode_value.strip():
            raise UserStateDataError("Stored playback mode is invalid.")
        try:
            playback_mode = PlaybackMode(mode_value)
        except ValueError as exc:
            raise UserStateDataError("Stored playback mode is unknown.") from exc

        volume_value = row["volume_value"]
        if (
            isinstance(volume_value, bool)
            or not isinstance(volume_value, (int, float))
        ):
            raise UserStateDataError("Stored playback volume is invalid.")
        volume = float(volume_value)
        if not math.isfinite(volume) or not 0.0 <= volume <= 1.0:
            raise UserStateDataError("Stored playback volume is invalid.")

        muted_value = row["muted"]
        if type(muted_value) is not int or muted_value not in (0, 1):
            raise UserStateDataError("Stored playback mute state is invalid.")
        current_position = row["current_queue_position"]
        if current_position is not None and (
            type(current_position) is not int or current_position < 0
        ):
            raise UserStateDataError(
                "Stored current playback queue position is invalid."
            )
        current_key = row["current_track_key"]
        current_ref = (
            None
            if current_key is None
            else self._decode_session_track_key(
                current_key,
                field="current track_key",
            )
        )
        position_ms = row["position_ms"]
        if type(position_ms) is not int or position_ms < 0:
            raise UserStateDataError("Stored playback position is invalid.")
        updated_at = self._stored_timestamp(
            row["updated_at_utc"],
            field="updated_at_utc",
        )
        try:
            return PlaybackSessionSnapshot(
                playback_mode=playback_mode,
                volume=volume,
                muted=bool(muted_value),
                queue_track_refs=tuple(queue_refs),
                current_queue_position=current_position,
                current_track_ref=current_ref,
                position_ms=position_ms,
                updated_at_utc=updated_at,
            )
        except (TypeError, ValueError) as exc:
            raise UserStateDataError(
                "Stored playback session is internally inconsistent."
            ) from exc

    @classmethod
    def _decode_session_track_key(
        cls,
        value: object,
        *,
        field: str,
    ) -> TrackRef:
        if not isinstance(value, str):
            raise UserStateDataError(f"Stored {field} must be text.")
        try:
            return decode_persistent_track_ref(value)
        except PersistentTrackRefError as exc:
            raise UserStateDataError(
                f"Stored {field} is not a canonical durable TrackRef."
            ) from exc

    def clear_playback_session(self) -> bool:
        """Atomically clear only the playback session and its ordered queue."""

        with self._write_transaction() as connection:
            queue_cursor = connection.execute(
                "DELETE FROM playback_session_queue"
            )
            session_cursor = connection.execute("DELETE FROM playback_session")
            return queue_cursor.rowcount > 0 or session_cursor.rowcount > 0

    def save_application_window_state(
        self,
        state: ApplicationWindowState,
    ) -> None:
        """Atomically upsert the formal application's singleton window state."""

        if not isinstance(state, ApplicationWindowState):
            raise TypeError("state must be ApplicationWindowState")
        screen_name = validate_screen_name(state.screen_name)
        last_view_key = validate_last_view_key(state.last_view_key)
        timestamp = normalize_utc_timestamp(state.updated_at_utc)
        with self._write_transaction() as connection:
            connection.execute(
                """
                INSERT INTO application_window_state (
                    singleton_id,
                    normal_x,
                    normal_y,
                    normal_width,
                    normal_height,
                    is_maximized,
                    screen_name,
                    last_view_key,
                    updated_at_utc
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(singleton_id) DO UPDATE SET
                    normal_x = excluded.normal_x,
                    normal_y = excluded.normal_y,
                    normal_width = excluded.normal_width,
                    normal_height = excluded.normal_height,
                    is_maximized = excluded.is_maximized,
                    screen_name = excluded.screen_name,
                    last_view_key = excluded.last_view_key,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    state.normal_x,
                    state.normal_y,
                    state.normal_width,
                    state.normal_height,
                    int(state.is_maximized),
                    screen_name,
                    last_view_key,
                    timestamp,
                ),
            )

    def load_application_window_state(self) -> ApplicationWindowState | None:
        """Load and validate the singleton window state without using Qt."""

        self._require_initialized()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    singleton_id,
                    normal_x,
                    normal_y,
                    normal_width,
                    normal_height,
                    is_maximized,
                    screen_name,
                    last_view_key,
                    updated_at_utc
                FROM application_window_state
                ORDER BY singleton_id
                """
            ).fetchall()
        if not rows:
            return None
        if len(rows) != 1 or rows[0]["singleton_id"] != 1:
            raise UserStateDataError(
                "Stored application window state must contain one singleton row."
            )
        row = rows[0]
        for field in ("normal_x", "normal_y", "normal_width", "normal_height"):
            if type(row[field]) is not int:
                raise UserStateDataError(
                    f"Stored application window {field} is invalid."
                )
        maximized = row["is_maximized"]
        if type(maximized) is not int or maximized not in (0, 1):
            raise UserStateDataError(
                "Stored application window maximized state is invalid."
            )
        try:
            screen_name = validate_screen_name(row["screen_name"])
            last_view_key = validate_last_view_key(row["last_view_key"])
            updated_at = self._stored_timestamp(
                row["updated_at_utc"],
                field="updated_at_utc",
            )
            return ApplicationWindowState(
                normal_x=row["normal_x"],
                normal_y=row["normal_y"],
                normal_width=row["normal_width"],
                normal_height=row["normal_height"],
                is_maximized=bool(maximized),
                screen_name=screen_name,
                last_view_key=last_view_key,
                updated_at_utc=updated_at,
            )
        except (TypeError, ValueError) as exc:
            raise UserStateDataError(
                "Stored application window state is invalid."
            ) from exc

    def clear_application_window_state(self) -> bool:
        """Idempotently clear only the singleton application-window state."""

        with self._write_transaction() as connection:
            cursor = connection.execute("DELETE FROM application_window_state")
            return cursor.rowcount > 0

    def _require_initialized(self) -> None:
        if not self._initialized:
            raise UserStateSchemaError(
                "The user-state repository must be initialized before use."
            )
        if not self._database_path.is_file():
            raise UserStateDatabaseError(
                "The initialized user-state database is missing: "
                f"{self._database_path}."
            )

    @contextmanager
    def _write_transaction(self) -> Iterator[sqlite3.Connection]:
        self._require_initialized()
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                yield connection
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise

    @classmethod
    def _favorite_from_row(cls, row: sqlite3.Row) -> FavoriteRecord:
        track_ref = cls._decode_stored_track_key(row["track_key"])
        timestamp = cls._stored_timestamp(
            row["favorited_at_utc"],
            field="favorited_at_utc",
        )
        favorite_order = row["favorite_id"]
        if type(favorite_order) is not int or favorite_order <= 0:
            raise UserStateDataError("Stored favorite order is invalid.")
        return FavoriteRecord(
            track_ref=track_ref,
            favorited_at_utc=timestamp,
            favorite_order=favorite_order,
        )

    @classmethod
    def _play_stats_from_row(cls, row: sqlite3.Row) -> TrackPlayStats:
        track_ref = cls._decode_stored_track_key(row["track_key"])
        last_played_at = cls._stored_timestamp(
            row["last_played_at_utc"],
            field="last_played_at_utc",
        )
        order = row["last_played_order"]
        count = row["play_count"]
        if type(order) is not int or order <= 0:
            raise UserStateDataError("Stored recent-play order is invalid.")
        if type(count) is not int or count < 0:
            raise UserStateDataError("Stored play count is invalid.")
        counted_value = row["last_counted_at_utc"]
        counted_at = (
            None
            if counted_value is None
            else cls._stored_timestamp(
                counted_value,
                field="last_counted_at_utc",
            )
        )
        return TrackPlayStats(
            track_ref=track_ref,
            last_played_at_utc=last_played_at,
            last_played_order=order,
            play_count=count,
            last_counted_at_utc=counted_at,
        )

    @classmethod
    def _select_play_stats(
        cls,
        connection: sqlite3.Connection,
        track_key: str,
    ) -> TrackPlayStats | None:
        row = connection.execute(
            """
            SELECT
                track_key,
                last_played_at_utc,
                last_played_order,
                play_count,
                last_counted_at_utc
            FROM track_play_stats
            WHERE track_key = ?
            """,
            (track_key,),
        ).fetchone()
        return None if row is None else cls._play_stats_from_row(row)

    @staticmethod
    def _decode_stored_track_key(value: object) -> TrackRef:
        if not isinstance(value, str):
            raise UserStateDataError("Stored TrackRef must be text.")
        try:
            return decode_persistent_track_ref(value)
        except PersistentTrackRefError as exc:
            raise UserStateDataError(
                "Stored TrackRef is not a valid durable identity."
            ) from exc

    @staticmethod
    def _stored_timestamp(value: object, *, field: str) -> str:
        if not isinstance(value, str):
            raise UserStateDataError(f"Stored {field} must be text.")
        try:
            return normalize_utc_timestamp(value)
        except (TypeError, ValueError) as exc:
            raise UserStateDataError(f"Stored {field} is invalid.") from exc

    @contextmanager
    def _connect(
        self,
        *,
        create: bool = False,
        configure_journal: bool = True,
    ) -> Iterator[sqlite3.Connection]:
        if not create and not self._database_path.is_file():
            raise UserStateDatabaseError(
                f"The user-state database is missing: {self._database_path}."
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
                raise UserStateDatabaseError(
                    "SQLite foreign-key enforcement could not be enabled for "
                    f"{self._database_path}."
                )
            if configure_journal:
                self._configure_journal_mode(connection)
            yield connection
        except UserStateError:
            raise
        except sqlite3.Error as exc:
            self._raise_sqlite_error(exc)
        finally:
            if connection is not None:
                connection.close()

    @staticmethod
    def _configure_journal_mode(connection: sqlite3.Connection) -> None:
        row = connection.execute(
            f"PRAGMA journal_mode = {SQLITE_JOURNAL_MODE}"
        ).fetchone()
        if (
            row is None
            or not isinstance(row[0], str)
            or row[0].casefold() != SQLITE_JOURNAL_MODE
        ):
            raise UserStateDatabaseError(
                "SQLite DELETE journal mode could not be enabled for "
                "user-state.db."
            )

    @staticmethod
    def _pragma_integer(
        connection: sqlite3.Connection,
        name: str,
    ) -> int:
        if name not in {"application_id", "user_version"}:
            raise ValueError("unsupported SQLite integer PRAGMA")
        row = connection.execute(f"PRAGMA {name}").fetchone()
        if row is None or type(row[0]) is not int:
            raise UserStateSchemaError(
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
            WHERE type IN ('table', 'index', 'view', 'trigger')
              AND name NOT LIKE 'sqlite_%'
            ORDER BY type, name
            """
        ).fetchall()
        return tuple((str(row["type"]), str(row["name"])) for row in rows)

    @staticmethod
    def _validate_existing_identity(
        *,
        application_id: int,
        user_version: int,
        objects: tuple[tuple[str, str], ...],
    ) -> None:
        if application_id == 0:
            if user_version != 0 or objects:
                raise UserStateDatabaseIdentityError(
                    "The selected SQLite file is not an unclaimed blank "
                    "user-state database."
                )
            return
        if application_id != USER_STATE_APPLICATION_ID:
            raise UserStateDatabaseIdentityError(
                "The SQLite application identity does not match LoopNull "
                "user state."
            )
        if user_version < 0:
            raise UserStateSchemaError(
                "The user-state database declares an invalid schema version."
            )
        if user_version > CURRENT_SCHEMA_VERSION:
            raise UserStateVersionTooNewError(
                "The user-state database was created by a newer application."
            )
        if user_version == 0 and objects:
            raise UserStateSchemaError(
                "Version zero of user-state.db must not contain application "
                "objects."
            )
        if user_version == 1 and objects:
            raise UserStateSchemaError(
                "Schema version 1 of user-state.db must not contain "
                "application objects."
            )
        if user_version == 2 and objects != _V2_APPLICATION_OBJECTS:
            raise UserStateSchemaError(
                "Schema version 2 of user-state.db contains an unexpected "
                "application schema."
            )
        if user_version == 3 and objects != _V3_APPLICATION_OBJECTS:
            raise UserStateSchemaError(
                "Schema version 3 of user-state.db contains an unexpected "
                "application schema."
            )
        if user_version == 4 and objects != _V4_APPLICATION_OBJECTS:
            raise UserStateSchemaError(
                "Schema version 4 of user-state.db contains an unexpected "
                "application schema."
            )

    def _validate_current_database(
        self,
        connection: sqlite3.Connection,
    ) -> None:
        application_id = self._pragma_integer(connection, "application_id")
        user_version = self._pragma_integer(connection, "user_version")
        if application_id != USER_STATE_APPLICATION_ID:
            raise UserStateDatabaseIdentityError(
                "The user-state application identity is missing."
            )
        if user_version < 0:
            raise UserStateSchemaError(
                "The user-state database declares an invalid schema version."
            )
        if user_version > CURRENT_SCHEMA_VERSION:
            raise UserStateVersionTooNewError(
                "The user-state database was created by a newer application."
            )
        if user_version != CURRENT_SCHEMA_VERSION:
            raise UserStateSchemaError(
                "The user-state schema version is incompatible."
            )
        if self._application_objects(connection) != _V4_APPLICATION_OBJECTS:
            raise UserStateSchemaError(
                "Schema version 4 of user-state.db contains an unexpected "
                "application schema."
            )
        self._validate_v2_schema(connection)
        self._validate_v3_schema(connection)
        self._validate_v4_schema(connection)

    @classmethod
    def _validate_v2_schema(cls, connection: sqlite3.Connection) -> None:
        expected_columns = {
            "favorites": (
                ("favorite_id", "INTEGER", 0, None, 1),
                ("track_key", "TEXT", 1, None, 0),
                ("favorited_at_utc", "TEXT", 1, None, 0),
            ),
            "track_play_stats": (
                ("track_key", "TEXT", 1, None, 1),
                ("last_played_at_utc", "TEXT", 1, None, 0),
                ("last_played_order", "INTEGER", 1, None, 0),
                ("play_count", "INTEGER", 1, "0", 0),
                ("last_counted_at_utc", "TEXT", 0, None, 0),
            ),
        }
        for table, expected in expected_columns.items():
            rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
            actual = tuple(
                (
                    row["name"],
                    str(row["type"]).upper(),
                    row["notnull"],
                    row["dflt_value"],
                    row["pk"],
                )
                for row in rows
            )
            if actual != expected:
                raise UserStateSchemaError(
                    f"The {table} table does not match schema version 2."
                )
        if not cls._has_unique_index(connection, "favorites", ("track_key",)):
            raise UserStateSchemaError(
                "The favorites TrackRef uniqueness constraint is missing."
            )
        if not cls._has_unique_index(
            connection,
            "track_play_stats",
            ("last_played_order",),
        ):
            raise UserStateSchemaError(
                "The recent-play ordering constraint is missing."
            )
        sql_row = connection.execute(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'table' AND name = 'track_play_stats'
            """
        ).fetchone()
        schema_sql = "" if sql_row is None else str(sql_row["sql"]).casefold()
        if (
            "check (last_played_order > 0)" not in schema_sql
            or "check (play_count >= 0)" not in schema_sql
        ):
            raise UserStateSchemaError(
                "The play-stat value constraints are missing."
            )

    @classmethod
    def _validate_v3_schema(cls, connection: sqlite3.Connection) -> None:
        expected_columns = {
            "playback_session": (
                ("singleton_id", "INTEGER", 0, None, 1),
                ("playback_mode", "TEXT", 1, None, 0),
                ("volume_value", "REAL", 1, None, 0),
                ("muted", "INTEGER", 1, None, 0),
                ("current_queue_position", "INTEGER", 0, None, 0),
                ("current_track_key", "TEXT", 0, None, 0),
                ("position_ms", "INTEGER", 1, None, 0),
                ("updated_at_utc", "TEXT", 1, None, 0),
            ),
            "playback_session_queue": (
                ("queue_position", "INTEGER", 0, None, 1),
                ("track_key", "TEXT", 1, None, 0),
            ),
        }
        for table, expected in expected_columns.items():
            rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
            actual = tuple(
                (
                    row["name"],
                    str(row["type"]).upper(),
                    row["notnull"],
                    row["dflt_value"],
                    row["pk"],
                )
                for row in rows
            )
            if actual != expected:
                raise UserStateSchemaError(
                    f"The {table} table does not match schema version 3."
                )
        session_sql_row = connection.execute(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'table' AND name = 'playback_session'
            """
        ).fetchone()
        queue_sql_row = connection.execute(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'table' AND name = 'playback_session_queue'
            """
        ).fetchone()
        session_sql = (
            "" if session_sql_row is None else str(session_sql_row["sql"])
        ).casefold()
        queue_sql = (
            "" if queue_sql_row is None else str(queue_sql_row["sql"])
        ).casefold()
        required_session_fragments = (
            "check (singleton_id = 1)",
            "muted in (0, 1)",
            "current_queue_position >= 0",
            "position_ms >= 0",
            "volume_value >= 0.0",
            "volume_value <= 1.0",
            "length(updated_at_utc) = 27",
        )
        if any(
            fragment not in session_sql
            for fragment in required_session_fragments
        ):
            raise UserStateSchemaError(
                "The playback-session value constraints are missing."
            )
        if "queue_position >= 0" not in queue_sql:
            raise UserStateSchemaError(
                "The playback queue position constraint is missing."
            )

    @classmethod
    def _validate_v4_schema(cls, connection: sqlite3.Connection) -> None:
        expected = (
            ("singleton_id", "INTEGER", 0, None, 1),
            ("normal_x", "INTEGER", 1, None, 0),
            ("normal_y", "INTEGER", 1, None, 0),
            ("normal_width", "INTEGER", 1, None, 0),
            ("normal_height", "INTEGER", 1, None, 0),
            ("is_maximized", "INTEGER", 1, None, 0),
            ("screen_name", "TEXT", 0, None, 0),
            ("last_view_key", "TEXT", 0, None, 0),
            ("updated_at_utc", "TEXT", 1, None, 0),
        )
        rows = connection.execute(
            "PRAGMA table_info(application_window_state)"
        ).fetchall()
        actual = tuple(
            (
                row["name"],
                str(row["type"]).upper(),
                row["notnull"],
                row["dflt_value"],
                row["pk"],
            )
            for row in rows
        )
        if actual != expected:
            raise UserStateSchemaError(
                "The application_window_state table does not match schema version 4."
            )
        sql_row = connection.execute(
            """
            SELECT sql FROM sqlite_master
            WHERE type = 'table' AND name = 'application_window_state'
            """
        ).fetchone()
        schema_sql = (
            "" if sql_row is None else str(sql_row["sql"])
        ).casefold()
        required_fragments = (
            "check (singleton_id = 1)",
            "check (normal_width > 0)",
            "check (normal_height > 0)",
            "check (is_maximized in (0, 1))",
        )
        if any(fragment not in schema_sql for fragment in required_fragments):
            raise UserStateSchemaError(
                "The application-window value constraints are missing."
            )

    @staticmethod
    def _has_unique_index(
        connection: sqlite3.Connection,
        table: str,
        columns: tuple[str, ...],
    ) -> bool:
        for row in connection.execute(f"PRAGMA index_list({table})").fetchall():
            if row["unique"] != 1:
                continue
            index_name = str(row["name"]).replace('"', '""')
            indexed = tuple(
                value["name"]
                for value in connection.execute(
                    f'PRAGMA index_info("{index_name}")'
                ).fetchall()
            )
            if indexed == columns:
                return True
        return False

    def _validate_integrity(self, connection: sqlite3.Connection) -> None:
        try:
            rows = connection.execute("PRAGMA quick_check").fetchall()
        except sqlite3.Error as exc:
            self._raise_sqlite_error(exc)
        messages = tuple(
            row[0] for row in rows if isinstance(row[0], str)
        )
        if messages != ("ok",):
            raise UserStateDatabaseCorruptError(
                "The user-state database failed SQLite integrity checks: "
                f"{self._database_path}."
            )

    def _raise_sqlite_error(self, error: sqlite3.Error) -> NoReturn:
        message = str(error).casefold()
        self._logger.error(
            "SQLite user-state operation failed for %s",
            self._database_path,
            exc_info=(type(error), error, error.__traceback__),
        )
        if "locked" in message or "busy" in message:
            raise UserStateDatabaseBusyError(
                f"The user-state database is busy: {self._database_path}."
            ) from error
        if any(marker in message for marker in _CORRUPTION_MESSAGES):
            raise UserStateDatabaseCorruptError(
                "The user-state database is invalid or corrupt: "
                f"{self._database_path}."
            ) from error
        raise UserStateDatabaseError(
            "The user-state database operation failed: "
            f"{self._database_path}."
        ) from error
