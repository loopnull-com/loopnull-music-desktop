from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Final

from .errors import ConfigurationError

SUPPORTED_LOG_LEVELS: Final = frozenset(
    {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
)
LEGACY_SCHEMA_VERSION: Final = 1
CURRENT_SCHEMA_VERSION: Final = 2


class CloseBehavior(str, Enum):
    CLOSE_TO_TRAY = "close_to_tray"
    EXIT = "exit"


@dataclass(frozen=True, slots=True)
class WindowSettings:
    width: int
    height: int
    minimum_width: int
    minimum_height: int
    start_maximized: bool


@dataclass(frozen=True, slots=True)
class LoggingSettings:
    level: str
    max_bytes: int
    backup_count: int


@dataclass(frozen=True, slots=True)
class DesktopSettings:
    close_behavior: CloseBehavior


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    schema_version: int
    window: WindowSettings
    logging: LoggingSettings
    desktop: DesktopSettings


@dataclass(frozen=True, slots=True)
class ConfigLoadResult:
    settings: ApplicationSettings
    created: bool
    recovered: bool
    backup_path: Path | None
    warning: str | None
    upgraded: bool = False


DEFAULT_APPLICATION_SETTINGS: Final = ApplicationSettings(
    schema_version=CURRENT_SCHEMA_VERSION,
    window=WindowSettings(
        width=1280,
        height=800,
        minimum_width=960,
        minimum_height=640,
        start_maximized=False,
    ),
    logging=LoggingSettings(
        level="INFO",
        max_bytes=2_097_152,
        backup_count=3,
    ),
    desktop=DesktopSettings(
        close_behavior=CloseBehavior.CLOSE_TO_TRAY,
    ),
)

BackupPathFactory = Callable[[Path], Path]
SettingsWriter = Callable[[Path, ApplicationSettings], None]


class _ConfigurationReadError(ConfigurationError):
    pass


def _expect_exact_fields(
    value: object,
    *,
    section: str,
    required: frozenset[str],
    source: Path,
) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise ConfigurationError(
            f"Configuration section {section!r} must be a JSON object: {source}"
        )
    actual = frozenset(value)
    missing = sorted(required - actual)
    unknown = sorted(actual - required)
    if missing:
        raise ConfigurationError(
            f"Configuration section {section!r} is missing required fields "
            f"{missing}: {source}"
        )
    if unknown:
        raise ConfigurationError(
            f"Configuration section {section!r} contains unknown fields "
            f"{unknown}: {source}"
        )
    return value


def _require_integer(
    value: object,
    *,
    field: str,
    source: Path,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if type(value) is not int:
        raise ConfigurationError(
            f"Configuration field {field!r} must be an integer: {source}"
        )
    if minimum is not None and value < minimum:
        raise ConfigurationError(
            f"Configuration field {field!r} must be at least {minimum}: {source}"
        )
    if maximum is not None and value > maximum:
        raise ConfigurationError(
            f"Configuration field {field!r} must not exceed {maximum}: {source}"
        )
    return value


def _require_boolean(value: object, *, field: str, source: Path) -> bool:
    if type(value) is not bool:
        raise ConfigurationError(
            f"Configuration field {field!r} must be a boolean: {source}"
        )
    return value


def parse_application_settings(
    document: object,
    *,
    source: str | Path = Path("settings.json"),
) -> ApplicationSettings:
    source_path = Path(source).expanduser().resolve()
    if not isinstance(document, dict):
        raise ConfigurationError(
            f"Configuration section 'root' must be a JSON object: {source_path}"
        )
    schema_version = _require_integer(
        document.get("schema_version"),
        field="schema_version",
        source=source_path,
    )
    if schema_version not in {LEGACY_SCHEMA_VERSION, CURRENT_SCHEMA_VERSION}:
        raise ConfigurationError(
            f"Unsupported configuration schema_version {schema_version} at "
            f"{source_path}; expected {LEGACY_SCHEMA_VERSION} or "
            f"{CURRENT_SCHEMA_VERSION}."
        )
    root_fields = {"schema_version", "window", "logging"}
    if schema_version == CURRENT_SCHEMA_VERSION:
        root_fields.add("desktop")
    top = _expect_exact_fields(
        document,
        section="root",
        required=frozenset(root_fields),
        source=source_path,
    )

    window_document = _expect_exact_fields(
        top["window"],
        section="window",
        required=frozenset(
            {
                "width",
                "height",
                "minimum_width",
                "minimum_height",
                "start_maximized",
            }
        ),
        source=source_path,
    )
    width = _require_integer(
        window_document["width"],
        field="window.width",
        source=source_path,
        minimum=320,
        maximum=16_384,
    )
    height = _require_integer(
        window_document["height"],
        field="window.height",
        source=source_path,
        minimum=240,
        maximum=16_384,
    )
    minimum_width = _require_integer(
        window_document["minimum_width"],
        field="window.minimum_width",
        source=source_path,
        minimum=320,
        maximum=16_384,
    )
    minimum_height = _require_integer(
        window_document["minimum_height"],
        field="window.minimum_height",
        source=source_path,
        minimum=240,
        maximum=16_384,
    )
    if minimum_width > width:
        raise ConfigurationError(
            "Configuration field 'window.minimum_width' must not exceed "
            f"'window.width': {source_path}"
        )
    if minimum_height > height:
        raise ConfigurationError(
            "Configuration field 'window.minimum_height' must not exceed "
            f"'window.height': {source_path}"
        )
    window = WindowSettings(
        width=width,
        height=height,
        minimum_width=minimum_width,
        minimum_height=minimum_height,
        start_maximized=_require_boolean(
            window_document["start_maximized"],
            field="window.start_maximized",
            source=source_path,
        ),
    )

    logging_document = _expect_exact_fields(
        top["logging"],
        section="logging",
        required=frozenset({"level", "max_bytes", "backup_count"}),
        source=source_path,
    )
    level = logging_document["level"]
    if type(level) is not str:
        raise ConfigurationError(
            f"Configuration field 'logging.level' must be a string: {source_path}"
        )
    if level not in SUPPORTED_LOG_LEVELS:
        choices = ", ".join(sorted(SUPPORTED_LOG_LEVELS))
        raise ConfigurationError(
            f"Unsupported logging level {level!r} at {source_path}; "
            f"expected one of: {choices}."
        )
    logging_settings = LoggingSettings(
        level=level,
        max_bytes=_require_integer(
            logging_document["max_bytes"],
            field="logging.max_bytes",
            source=source_path,
            minimum=1,
        ),
        backup_count=_require_integer(
            logging_document["backup_count"],
            field="logging.backup_count",
            source=source_path,
            minimum=0,
        ),
    )

    desktop_settings = DEFAULT_APPLICATION_SETTINGS.desktop
    if schema_version == CURRENT_SCHEMA_VERSION:
        desktop_document = _expect_exact_fields(
            top["desktop"],
            section="desktop",
            required=frozenset({"close_behavior"}),
            source=source_path,
        )
        close_behavior_value = desktop_document["close_behavior"]
        if not isinstance(close_behavior_value, str):
            raise ConfigurationError(
                "Configuration field 'desktop.close_behavior' must be a "
                f"string: {source_path}"
            )
        try:
            close_behavior = CloseBehavior(close_behavior_value)
        except ValueError as exc:
            choices = ", ".join(value.value for value in CloseBehavior)
            raise ConfigurationError(
                "Unsupported configuration field 'desktop.close_behavior' "
                f"value {close_behavior_value!r} at {source_path}; expected "
                f"one of: {choices}."
            ) from exc
        desktop_settings = DesktopSettings(close_behavior=close_behavior)
    return ApplicationSettings(
        schema_version=CURRENT_SCHEMA_VERSION,
        window=window,
        logging=logging_settings,
        desktop=desktop_settings,
    )


def application_settings_to_document(
    settings: ApplicationSettings,
) -> dict[str, Any]:
    document = asdict(settings)
    document["desktop"]["close_behavior"] = (
        settings.desktop.close_behavior.value
    )
    return document


def with_close_behavior(
    settings: ApplicationSettings,
    behavior: CloseBehavior | str,
) -> ApplicationSettings:
    if not isinstance(settings, ApplicationSettings):
        raise TypeError("settings must be ApplicationSettings")
    try:
        normalized = (
            behavior
            if isinstance(behavior, CloseBehavior)
            else CloseBehavior(behavior)
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("behavior must be a supported CloseBehavior") from exc
    return replace(
        settings,
        schema_version=CURRENT_SCHEMA_VERSION,
        desktop=DesktopSettings(close_behavior=normalized),
    )


def write_application_settings_atomically(
    path: str | Path,
    settings: ApplicationSettings,
) -> None:
    settings_path = Path(path).expanduser().resolve()
    temporary_path: Path | None = None
    try:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=settings_path.parent,
            prefix=f".{settings_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
            json.dump(
                application_settings_to_document(settings),
                temporary_file,
                ensure_ascii=False,
                indent=2,
            )
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        os.replace(temporary_path, settings_path)
        temporary_path = None
    except OSError as exc:
        raise ConfigurationError(
            f"Could not atomically write configuration file {settings_path}: "
            f"{exc}. Check folder permissions and available disk space."
        ) from exc
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def _current_local_time() -> datetime:
    return datetime.now().astimezone()


def invalid_backup_path(
    settings_path: Path,
    *,
    now_provider: Callable[[], datetime] = _current_local_time,
) -> Path:
    timestamp = now_provider().strftime("%Y%m%dT%H%M%S")
    return settings_path.with_name(
        f"{settings_path.stem}.invalid-{timestamp}{settings_path.suffix}"
    )


def _load_document(settings_path: Path) -> object:
    try:
        raw = settings_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _ConfigurationReadError(
            f"Could not read configuration file {settings_path}: {exc}. "
            "Check file and folder permissions."
        ) from exc
    except UnicodeError as exc:
        raise ConfigurationError(
            f"Configuration file is not valid UTF-8: {settings_path}: {exc}"
        ) from exc
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigurationError(
            f"Configuration file is not valid UTF-8 JSON: {settings_path}: {exc}"
        ) from exc


def load_application_settings(
    path: str | Path,
    *,
    backup_path_factory: BackupPathFactory | None = None,
    settings_writer: SettingsWriter = write_application_settings_atomically,
) -> ConfigLoadResult:
    settings_path = Path(path).expanduser().resolve()
    if not settings_path.exists():
        try:
            settings_writer(settings_path, DEFAULT_APPLICATION_SETTINGS)
        except ConfigurationError:
            raise
        except OSError as exc:
            raise ConfigurationError(
                f"Could not create default configuration {settings_path}: {exc}"
            ) from exc
        return ConfigLoadResult(
            settings=DEFAULT_APPLICATION_SETTINGS,
            created=True,
            recovered=False,
            backup_path=None,
            warning=None,
            upgraded=False,
        )
    if not settings_path.is_file():
        raise ConfigurationError(
            f"Configuration path is not a file: {settings_path}. "
            "Remove or rename the conflicting path."
        )

    try:
        document = _load_document(settings_path)
        settings = parse_application_settings(document, source=settings_path)
    except _ConfigurationReadError:
        raise
    except ConfigurationError as invalid_error:
        factory = backup_path_factory or invalid_backup_path
        candidate = Path(factory(settings_path)).expanduser()
        if not candidate.is_absolute():
            candidate = settings_path.parent / candidate
        backup_path = candidate.resolve()
        if backup_path == settings_path or backup_path.exists():
            raise ConfigurationError(
                "Could not preserve the invalid configuration because the backup "
                f"path is unsafe or already exists: {backup_path}. "
                f"The original file remains at {settings_path}."
            ) from invalid_error
        try:
            settings_path.rename(backup_path)
        except OSError as exc:
            raise ConfigurationError(
                "Could not preserve the invalid configuration "
                f"{settings_path} as {backup_path}: {exc}. "
                "The original file was not overwritten."
            ) from exc
        try:
            settings_writer(settings_path, DEFAULT_APPLICATION_SETTINGS)
        except (ConfigurationError, OSError) as exc:
            raise ConfigurationError(
                "The invalid configuration was preserved at "
                f"{backup_path}, but a default configuration could not be written "
                f"to {settings_path}: {exc}"
            ) from exc
        warning = (
            f"Invalid configuration was preserved at {backup_path}; "
            f"default settings were written to {settings_path}. "
            f"Validation error: {invalid_error}"
        )
        return ConfigLoadResult(
            settings=DEFAULT_APPLICATION_SETTINGS,
            created=False,
            recovered=True,
            backup_path=backup_path,
            warning=warning,
            upgraded=False,
        )

    upgraded = bool(
        isinstance(document, dict)
        and document.get("schema_version") == LEGACY_SCHEMA_VERSION
    )
    if upgraded:
        try:
            settings_writer(settings_path, settings)
        except ConfigurationError:
            raise
        except OSError as exc:
            raise ConfigurationError(
                f"Could not upgrade configuration {settings_path}: {exc}"
            ) from exc
    return ConfigLoadResult(
        settings=settings,
        created=False,
        recovered=False,
        backup_path=None,
        warning=None,
        upgraded=upgraded,
    )
