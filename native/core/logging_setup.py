from __future__ import annotations

import logging
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Final, TextIO

from .config import LoggingSettings
from .errors import LoggingSetupError

LOGGER_NAME: Final = "loopnull_music"
LOG_FILENAME: Final = "loopnull-music.log"
_HANDLER_MARKER: Final = "_loopnull_music_managed_handler"
_DEFAULT_STREAM: Final = object()
_qt_handler_state = threading.local()
_QUOTED_ABSOLUTE_PATH: Final = re.compile(
    r"'((?:[A-Za-z]:[\\/]|/)[^'\r\n]+)'"
)


@dataclass(frozen=True, slots=True)
class LoggingRuntime:
    logger: logging.Logger
    log_file: Path


@dataclass(frozen=True, slots=True)
class QtMessageHandlerRegistration:
    previous_handler: Callable[[Any, Any, str], None] | None
    installed_handler: Callable[[Any, Any, str], None]

    def restore(self) -> None:
        from PySide6.QtCore import qInstallMessageHandler

        qInstallMessageHandler(self.previous_handler)


def _is_managed_handler(handler: logging.Handler) -> bool:
    return bool(getattr(handler, _HANDLER_MARKER, False))


def _remove_managed_handlers(logger: logging.Logger) -> None:
    for handler in tuple(logger.handlers):
        if not _is_managed_handler(handler):
            continue
        logger.removeHandler(handler)
        handler.close()


def configure_application_logging(
    log_root: str | Path,
    settings: LoggingSettings,
    *,
    include_console: bool = False,
    stream: TextIO | None | object = _DEFAULT_STREAM,
) -> LoggingRuntime:
    resolved_log_root = Path(log_root).expanduser().resolve()
    log_file = (resolved_log_root / LOG_FILENAME).resolve()
    logger = logging.getLogger(LOGGER_NAME)
    _remove_managed_handlers(logger)
    logger.setLevel(getattr(logging, settings.level))
    logger.propagate = False
    logger.disabled = False

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    created_handlers: list[logging.Handler] = []
    try:
        resolved_log_root.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=settings.max_bytes,
            backupCount=settings.backup_count,
            encoding="utf-8",
        )
        setattr(file_handler, _HANDLER_MARKER, True)
        file_handler.setLevel(getattr(logging, settings.level))
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        created_handlers.append(file_handler)

        console_stream = sys.stderr if stream is _DEFAULT_STREAM else stream
        if include_console and console_stream is not None:
            console_handler = logging.StreamHandler(console_stream)
            setattr(console_handler, _HANDLER_MARKER, True)
            console_handler.setLevel(getattr(logging, settings.level))
            console_handler.setFormatter(formatter)
            logger.addHandler(console_handler)
            created_handlers.append(console_handler)
    except (OSError, ValueError) as exc:
        for handler in created_handlers:
            logger.removeHandler(handler)
            handler.close()
        raise LoggingSetupError(
            f"Could not initialize the formal log file {log_file}: {exc}. "
            "Check log folder permissions and available disk space."
        ) from exc

    return LoggingRuntime(logger=logger, log_file=log_file)


def shutdown_application_logging() -> None:
    logger = logging.getLogger(LOGGER_NAME)
    _remove_managed_handlers(logger)


def get_active_log_file() -> Path | None:
    logger = logging.getLogger(LOGGER_NAME)
    for handler in logger.handlers:
        if _is_managed_handler(handler) and isinstance(
            handler, RotatingFileHandler
        ):
            return Path(handler.baseFilename).resolve()
    return None


def _qt_message_level(message_type: Any) -> int:
    from PySide6.QtCore import QtMsgType

    mapping = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }
    return mapping.get(message_type, logging.WARNING)


def _qt_context_text(context: Any) -> str:
    values = (
        ("category", getattr(context, "category", None)),
        ("file", getattr(context, "file", None)),
        ("line", getattr(context, "line", None)),
        ("function", getattr(context, "function", None)),
    )
    details = [
        f"{name}={value}"
        for name, value in values
        if value not in (None, "", 0)
    ]
    return " | ".join(details)


def _sanitize_qt_message(context: Any, message: str) -> str:
    category = str(getattr(context, "category", "") or "")
    if not category.startswith("qt.multimedia"):
        return message

    def basename_only(match: re.Match[str]) -> str:
        raw_path = match.group(1)
        normalized = raw_path.replace("\\", "/")
        filename = normalized.rsplit("/", 1)[-1]
        return f"'{filename or '[media path redacted]'}'"

    return _QUOTED_ABSOLUTE_PATH.sub(basename_only, message)


def log_qt_message(
    message_type: Any,
    context: Any,
    message: str,
    *,
    logger: logging.Logger | None = None,
) -> None:
    target_logger = logger or logging.getLogger(f"{LOGGER_NAME}.qt")
    context_text = _qt_context_text(context)
    safe_message = _sanitize_qt_message(context, message)
    rendered = f"{safe_message} | {context_text}" if context_text else safe_message
    target_logger.log(_qt_message_level(message_type), rendered)


def install_qt_message_handler(
    logger: logging.Logger | None = None,
) -> QtMessageHandlerRegistration:
    from PySide6.QtCore import qInstallMessageHandler

    target_logger = logger or logging.getLogger(f"{LOGGER_NAME}.qt")

    def handler(message_type: Any, context: Any, message: str) -> None:
        if getattr(_qt_handler_state, "active", False):
            return
        _qt_handler_state.active = True
        try:
            log_qt_message(
                message_type,
                context,
                message,
                logger=target_logger,
            )
        finally:
            _qt_handler_state.active = False

    previous_handler = qInstallMessageHandler(handler)
    return QtMessageHandlerRegistration(
        previous_handler=previous_handler,
        installed_handler=handler,
    )
