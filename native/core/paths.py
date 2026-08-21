from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .errors import WritableDataError
from .runtime import RuntimeMode, runtime_executable_path


@dataclass(frozen=True, slots=True)
class PathLayout:
    runtime_mode: RuntimeMode
    app_root: Path
    runtime_root: Path
    qml_root: Path
    user_data_root: Path
    config_root: Path
    settings_file: Path
    database_root: Path
    user_library_database_file: Path
    user_state_db: Path
    managed_import_root: Path
    log_root: Path
    temp_root: Path
    ipc_root: Path
    instance_lock_file: Path

    @property
    def managed_audio_root(self) -> Path:
        """Application-owned imported audio directory; no I/O is performed."""
        return (self.managed_import_root / "audio").resolve()

    @property
    def managed_artwork_root(self) -> Path:
        """Application-owned derived artwork directory; no I/O is performed."""
        return (self.managed_import_root / "artwork").resolve()

    @property
    def managed_staging_root(self) -> Path:
        """Same-volume staging directory used by atomic asset operations."""
        return (self.managed_import_root / ".staging").resolve()


def default_source_app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def default_source_runtime_root() -> Path:
    return default_source_app_root().parent


def _absolute_path(path: str | Path, *, relative_to: Path) -> Path:
    expanded = Path(path).expanduser()
    if not expanded.is_absolute():
        expanded = relative_to / expanded
    return expanded.resolve()


def _default_local_app_data_root() -> Path:
    configured = os.environ.get("LOCALAPPDATA")
    if configured:
        return _absolute_path(configured, relative_to=Path.home())
    if os.name == "nt":
        return (Path.home() / "AppData" / "Local").resolve()
    return (Path.home() / ".local" / "share").resolve()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _test_root() -> Path | None:
    if os.environ.get("LOOPNULL_TEST_ACTIVE") != "1":
        return None
    configured = os.environ.get("LOOPNULL_TEST_ROOT")
    if not configured:
        raise RuntimeError(
            "LOOPNULL_TEST_ACTIVE requires an isolated LOOPNULL_TEST_ROOT"
        )
    return Path(configured).expanduser().resolve()


def _protected_test_roots() -> tuple[Path, ...]:
    raw = os.environ.get(
        "LOOPNULL_TEST_PROTECTED_WRITE_ROOTS",
        os.environ.get("LOOPNULL_TEST_PROTECTED_ROOTS", "[]"),
    )
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "test protected roots must be a JSON path list"
        ) from exc
    if not isinstance(values, list) or not all(
        isinstance(value, str) for value in values
    ):
        raise RuntimeError(
            "test protected roots must be a JSON path list"
        )
    return tuple(Path(value).expanduser().resolve() for value in values)


def assert_test_layout_is_isolated(layout: PathLayout) -> None:
    """Fail before test-enabled application code can prepare formal data."""
    if _test_root() is None:
        return
    writable_root = layout.user_data_root.resolve()
    for protected in _protected_test_roots():
        if _is_within(writable_root, protected) or _is_within(
            protected, writable_root
        ):
            raise RuntimeError(
                "Test runtime refused protected writable user data: "
                f"{writable_root} overlaps {protected}"
            )


def build_path_layout(
    runtime_mode: RuntimeMode,
    *,
    app_root: Path | None = None,
    runtime_root: Path | None = None,
    local_app_data_root: Path | None = None,
) -> PathLayout:
    """Build an absolute, immutable layout without creating directories."""
    isolated_test_root = _test_root()
    if isolated_test_root is not None:
        if runtime_root is None:
            runtime_root = isolated_test_root / "runtime" / runtime_mode.value
        if local_app_data_root is None:
            local_app_data_root = isolated_test_root / "local-app-data"
    source_app_root = default_source_app_root()
    resolved_app_root = _absolute_path(
        source_app_root if app_root is None else app_root,
        relative_to=default_source_runtime_root(),
    )

    if runtime_root is not None:
        resolved_runtime_root = _absolute_path(
            runtime_root,
            relative_to=default_source_runtime_root(),
        )
    elif runtime_mode is RuntimeMode.SOURCE:
        resolved_runtime_root = resolved_app_root.parent
    else:
        executable = runtime_executable_path(frozen=True)
        if executable is None:
            raise RuntimeError("Deployment root could not be resolved")
        resolved_runtime_root = executable.parent.resolve()

    if runtime_mode is RuntimeMode.SOURCE:
        user_data_root = (
            resolved_runtime_root
            / ".runtime"
            / "native-desktop"
            / "user-data"
        ).resolve()
    elif runtime_mode is RuntimeMode.PORTABLE:
        user_data_root = (resolved_runtime_root / "user-data").resolve()
    else:
        local_root = _absolute_path(
            (
                _default_local_app_data_root()
                if local_app_data_root is None
                else local_app_data_root
            ),
            relative_to=Path.home(),
        )
        user_data_root = (local_root / "LoopNull Music").resolve()

    if runtime_mode is RuntimeMode.INSTALLED and (
        _is_within(user_data_root, resolved_app_root)
        or _is_within(user_data_root, resolved_runtime_root)
    ):
        raise ValueError(
            "Installed user data must not be stored in the application directory"
        )
    if runtime_mode in {RuntimeMode.SOURCE, RuntimeMode.PORTABLE} and not (
        _is_within(user_data_root, resolved_runtime_root)
    ):
        raise ValueError(
            f"{runtime_mode.value.title()} user data must stay in runtime_root"
        )

    return PathLayout(
        runtime_mode=runtime_mode,
        app_root=resolved_app_root,
        runtime_root=resolved_runtime_root,
        qml_root=(resolved_app_root / "qml").resolve(),
        user_data_root=user_data_root,
        config_root=(user_data_root / "config").resolve(),
        settings_file=(user_data_root / "config" / "settings.json").resolve(),
        database_root=(user_data_root / "database").resolve(),
        user_library_database_file=(
            user_data_root / "database" / "user-library.db"
        ).resolve(),
        user_state_db=(
            user_data_root / "database" / "user-state.db"
        ).resolve(),
        managed_import_root=(user_data_root / "imported-music").resolve(),
        log_root=(user_data_root / "logs").resolve(),
        temp_root=(user_data_root / "temp").resolve(),
        ipc_root=(user_data_root / "ipc").resolve(),
        instance_lock_file=(
            user_data_root / "ipc" / "loopnull-music.lock"
        ).resolve(),
    )


def ensure_writable_directories(layout: PathLayout) -> None:
    assert_test_layout_is_isolated(layout)
    for directory in (
        layout.user_data_root,
        layout.config_root,
        layout.managed_import_root,
        layout.log_root,
        layout.temp_root,
        layout.ipc_root,
    ):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise WritableDataError(
                "Could not prepare the writable native application directory "
                f"{directory}: {exc}. Check folder permissions and available disk space."
            ) from exc
