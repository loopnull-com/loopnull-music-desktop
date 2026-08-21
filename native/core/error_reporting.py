from __future__ import annotations

import logging
import sys
import tempfile
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Final, TextIO

from .errors import (
    ConfigurationError,
    LoggingSetupError,
    ResourceLoadError,
    SingleInstanceError,
    StartupError,
    WritableDataError,
)

_DEFAULT_STREAM: Final = object()
_MESSAGE_BOX_ERROR_ICON: Final = 0x00000010


@dataclass(frozen=True, slots=True)
class FatalErrorResult:
    user_message: str
    report_path: Path | None
    log_path: Path | None
    used_message_box: bool


def _current_local_time() -> datetime:
    return datetime.now().astimezone()


def format_exception_traceback(
    exception: BaseException,
    traceback_object: TracebackType | None = None,
) -> str:
    active_traceback = exception.__traceback__ if traceback_object is None else traceback_object
    return "".join(
        traceback.format_exception(
            type(exception),
            exception,
            active_traceback,
        )
    )


def _unique_report_path(directory: Path, timestamp: str) -> Path:
    initial = directory / f"startup-error-{timestamp}.log"
    if not initial.exists():
        return initial
    counter = 1
    while True:
        candidate = directory / f"startup-error-{timestamp}-{counter}.log"
        if not candidate.exists():
            return candidate
        counter += 1


def write_startup_error_report(
    exception: BaseException,
    *,
    traceback_text: str | None = None,
    report_directory: str | Path | None = None,
    now_provider: Callable[[], datetime] = _current_local_time,
) -> Path:
    directory = (
        Path(tempfile.gettempdir()) / "LoopNull Music"
        if report_directory is None
        else Path(report_directory)
    ).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    now = now_provider()
    report_path = _unique_report_path(
        directory,
        now.strftime("%Y%m%dT%H%M%S"),
    )
    rendered_traceback = traceback_text or format_exception_traceback(exception)
    content = (
        f"Time: {now.isoformat()}\n"
        f"Exception type: {type(exception).__name__}\n"
        f"Message: {exception}\n\n"
        "Traceback:\n"
        f"{rendered_traceback}"
    )
    report_path.write_text(content, encoding="utf-8")
    return report_path


def startup_error_category(exception: BaseException) -> str:
    if isinstance(exception, SingleInstanceError):
        return "单实例或本地通信错误"
    if isinstance(exception, ConfigurationError):
        return "配置错误"
    if isinstance(exception, ResourceLoadError):
        return "内部资源错误"
    if isinstance(exception, WritableDataError):
        return "用户数据目录错误"
    if isinstance(exception, LoggingSetupError):
        return "日志初始化错误"
    if isinstance(exception, StartupError):
        return "启动阶段错误"
    return "未知启动错误"


def build_fatal_user_message(
    exception: BaseException,
    *,
    log_path: Path | None,
    report_path: Path | None,
    report_error: BaseException | None = None,
) -> str:
    lines = [
        "LoopNull Music 无法启动。",
        f"错误类型：{startup_error_category(exception)}",
        f"简要信息：{exception}",
    ]
    if log_path is not None:
        lines.append(f"完整错误已写入日志：{log_path}")
    elif report_path is not None:
        lines.append(f"完整错误已写入故障报告：{report_path}")
    else:
        lines.append("故障报告无法保存，请检查系统临时目录权限。")
        if report_error is not None:
            lines.append(f"报告写入错误：{report_error}")
    return "\n".join(lines)


def _default_windows_message_box(
    owner: int | None,
    message: str,
    title: str,
    flags: int,
) -> int:
    import ctypes

    return int(ctypes.windll.user32.MessageBoxW(owner, message, title, flags))


def _write_stderr(message: str, stream: TextIO | None) -> None:
    if stream is None:
        return
    try:
        stream.write(f"{message}\n")
        stream.flush()
    except (OSError, ValueError):
        return


def show_fatal_error(
    message: str,
    *,
    platform_name: str | None = None,
    message_box: Callable[[int | None, str, str, int], int] | None = None,
    stderr: TextIO | None | object = _DEFAULT_STREAM,
) -> bool:
    active_platform = sys.platform if platform_name is None else platform_name
    active_stderr = sys.stderr if stderr is _DEFAULT_STREAM else stderr
    if active_platform == "win32":
        box = message_box or _default_windows_message_box
        try:
            box(
                None,
                message,
                "LoopNull Music 无法启动",
                _MESSAGE_BOX_ERROR_ICON,
            )
            return True
        except Exception:
            # A native dialog is best-effort; the same complete user message is
            # still delivered through the stderr fallback below.
            _write_stderr(message, active_stderr)
            return False
    _write_stderr(message, active_stderr)
    return False


def report_fatal_error(
    exception: BaseException,
    *,
    log_path: str | Path | None = None,
    traceback_text: str | None = None,
    report_writer: Callable[..., Path] = write_startup_error_report,
    platform_name: str | None = None,
    message_box: Callable[[int | None, str, str, int], int] | None = None,
    stderr: TextIO | None | object = _DEFAULT_STREAM,
) -> FatalErrorResult:
    resolved_log_path = (
        None if log_path is None else Path(log_path).expanduser().resolve()
    )
    report_path: Path | None = None
    report_error: BaseException | None = None
    if resolved_log_path is None:
        try:
            report_path = report_writer(
                exception,
                traceback_text=(
                    traceback_text or format_exception_traceback(exception)
                ),
            ).resolve()
        except Exception as exc:
            report_error = exc
    message = build_fatal_user_message(
        exception,
        log_path=resolved_log_path,
        report_path=report_path,
        report_error=report_error,
    )
    used_message_box = show_fatal_error(
        message,
        platform_name=platform_name,
        message_box=message_box,
        stderr=stderr,
    )
    return FatalErrorResult(
        user_message=message,
        report_path=report_path,
        log_path=resolved_log_path,
        used_message_box=used_message_box,
    )


def install_exception_hook(
    logger: logging.Logger,
    *,
    log_path: Path,
    reporter: Callable[..., FatalErrorResult] = report_fatal_error,
) -> Callable[[type[BaseException], BaseException, TracebackType | None], None]:
    previous_hook = sys.excepthook

    def exception_hook(
        exception_type: type[BaseException],
        exception: BaseException,
        traceback_object: TracebackType | None,
    ) -> None:
        if issubclass(exception_type, KeyboardInterrupt):
            previous_hook(exception_type, exception, traceback_object)
            return
        traceback_text = format_exception_traceback(
            exception,
            traceback_object,
        )
        logger.critical(
            "Unhandled main-thread exception",
            exc_info=(exception_type, exception, traceback_object),
        )
        reporter(
            exception,
            log_path=log_path,
            traceback_text=traceback_text,
        )

    sys.excepthook = exception_hook
    return previous_hook


def restore_exception_hook(
    previous_hook: Callable[
        [type[BaseException], BaseException, TracebackType | None],
        None,
    ],
) -> None:
    sys.excepthook = previous_hook
