from __future__ import annotations


class NativeApplicationError(Exception):
    """Base class for expected native application failures."""


class ConfigurationError(NativeApplicationError):
    """Raised when settings cannot be validated, preserved, or written."""


class ResourceLoadError(NativeApplicationError):
    """Raised when a required internal application resource is unavailable."""


class WritableDataError(NativeApplicationError):
    """Raised when a required user-writable directory cannot be prepared."""


class LoggingSetupError(NativeApplicationError):
    """Raised when the formal file logger cannot be initialized."""


class StartupError(NativeApplicationError):
    """Raised for a classified startup failure without a narrower type."""


class SingleInstanceError(NativeApplicationError):
    """Raised when the primary-instance lock or local IPC cannot be used safely."""


class IpcProtocolError(NativeApplicationError):
    """Raised when a local IPC frame violates the versioned protocol."""


class ExternalInputError(NativeApplicationError):
    """Raised when the external-input resolver cannot safely run as a batch."""


class UserLibraryError(NativeApplicationError):
    """Base class for expected user-library failures."""


class UserLibraryDatabaseError(UserLibraryError):
    """Raised when the writable user database cannot be opened or queried."""


class UserLibraryDatabaseBusyError(UserLibraryDatabaseError):
    """Raised when another process holds an incompatible SQLite lock."""


class UserLibraryDatabaseCorruptError(UserLibraryDatabaseError):
    """Raised when the user database is invalid SQLite or is corrupt."""


class UserLibraryDatabaseIdentityError(UserLibraryDatabaseError):
    """Raised when a SQLite file is not a LoopNull user-library database."""


class UserLibrarySchemaError(UserLibraryError):
    """Raised when the declared user-library schema is incompatible."""


class UserLibraryVersionTooNewError(UserLibrarySchemaError):
    """Raised when the database requires a newer application version."""


class UserLibraryMigrationError(UserLibrarySchemaError):
    """Raised when an ordered user-library schema migration fails."""


class UserSongDataError(UserLibraryError):
    """Raised when a user-song record cannot satisfy the domain contract."""


class UserSongPathError(UserSongDataError):
    """Raised when a persisted or requested user-song path is unsafe."""


class UserSongConflictError(UserSongDataError):
    """Raised when a stable user-song identity conflicts with another row."""


class UserSongAssetError(UserLibraryError):
    """Raised when managed user-song assets cannot be moved or removed safely."""


class UserSongAssetCompensationError(UserSongAssetError):
    """Raised when a failed asset operation cannot restore its prior state."""


class UserStateError(NativeApplicationError):
    """Base class for expected user-state persistence failures."""


class UserStateDatabaseError(UserStateError):
    """Raised when user-state.db cannot be opened or queried."""


class UserStateDatabaseBusyError(UserStateDatabaseError):
    """Raised when another process holds an incompatible SQLite lock."""


class UserStateDatabaseCorruptError(UserStateDatabaseError):
    """Raised when user-state.db is invalid SQLite or is corrupt."""


class UserStateDatabaseIdentityError(UserStateDatabaseError):
    """Raised when a SQLite file is not a LoopNull user-state database."""


class UserStateSchemaError(UserStateError):
    """Raised when the declared user-state schema is incompatible."""


class UserStateVersionTooNewError(UserStateSchemaError):
    """Raised when user-state.db requires a newer application version."""


class UserStateMigrationError(UserStateSchemaError):
    """Raised when an ordered user-state schema migration fails."""


class UserStateDataError(UserStateError):
    """Raised when durable user-state rows violate the domain contract."""


class UserStateRecordNotFoundError(UserStateDataError):
    """Raised when an operation requires an existing durable state row."""


class PersistentTrackRefError(UserStateError):
    """Raised when a TrackRef cannot be represented as durable user state."""


class TemporaryTrackRefPersistenceError(PersistentTrackRefError):
    """Raised when session-scoped media is requested for durable storage."""
