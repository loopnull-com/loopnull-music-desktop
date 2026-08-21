from __future__ import annotations

import sys
from enum import Enum
from pathlib import Path
from typing import Final


class RuntimeMode(Enum):
    SOURCE = "source"
    PORTABLE = "portable"
    INSTALLED = "installed"


_UNSET: Final = object()


def parse_runtime_mode(value: RuntimeMode | str) -> RuntimeMode:
    if isinstance(value, RuntimeMode):
        return value
    try:
        return RuntimeMode(value)
    except ValueError as exc:
        choices = ", ".join(mode.value for mode in RuntimeMode)
        raise ValueError(
            f"Unknown runtime mode {value!r}; expected one of: {choices}"
        ) from exc


def is_frozen_runtime(
    *,
    compiled_details: object | None = _UNSET,
    sys_frozen: bool | None = None,
) -> bool:
    """Detect a frozen runtime without requiring tests to mutate ``sys``."""
    if compiled_details is _UNSET:
        compiled_details = globals().get("__compiled__")
    if sys_frozen is None:
        sys_frozen = bool(getattr(sys, "frozen", False))
    return compiled_details is not None or sys_frozen


def runtime_executable_path(
    *,
    sys_executable: str | Path | None = None,
    argv0: str | Path | None = None,
    compiled_containing_dir: str | Path | None = None,
    compiled_details: object | None = _UNSET,
    frozen: bool | None = None,
) -> Path | None:
    """Return the deployed executable, not a Nuitka onefile payload path."""
    if compiled_details is _UNSET:
        compiled_details = globals().get("__compiled__")
    if frozen is None:
        frozen = is_frozen_runtime(compiled_details=compiled_details)
    if not frozen:
        return None

    executable = Path(sys_executable or sys.executable).expanduser().resolve()
    # Nuitka 4.x deliberately reports ``__compiled__.containing_dir`` as the
    # parent of an onedir/standalone distribution. ``sys.executable`` already
    # names the real deployed executable in that mode, so applying the
    # onefile fallback would move runtime_root one directory too high.
    compiled_standalone = bool(
        getattr(compiled_details, "standalone", False)
        if compiled_details is not None
        else False
    )
    compiled_onefile = bool(
        getattr(compiled_details, "onefile", False)
        if compiled_details is not None
        else False
    )
    if compiled_standalone and not compiled_onefile:
        return executable

    containing_dir_value = compiled_containing_dir
    if containing_dir_value is None and compiled_details is not None:
        containing_dir_value = getattr(compiled_details, "containing_dir", None)
    if containing_dir_value is None:
        return executable

    containing_dir = Path(containing_dir_value).expanduser().resolve()
    if executable.parent == containing_dir:
        return executable

    original_name = Path(argv0 or sys.argv[0]).name
    return containing_dir / (original_name or executable.name)


def determine_runtime_mode(
    explicit_mode: RuntimeMode | str | None = None,
    *,
    frozen: bool | None = None,
    runtime_root: str | Path | None = None,
) -> RuntimeMode:
    """Apply explicit override first, then the frozen portable flag rule."""
    if explicit_mode is not None:
        return parse_runtime_mode(explicit_mode)

    frozen_state = is_frozen_runtime() if frozen is None else frozen
    if not frozen_state:
        return RuntimeMode.SOURCE

    if runtime_root is None:
        executable = runtime_executable_path(frozen=True)
        if executable is None:
            raise RuntimeError("Frozen runtime executable could not be resolved")
        deployment_root = executable.parent
    else:
        deployment_root = Path(runtime_root).expanduser().resolve()

    if (deployment_root / "portable.flag").is_file():
        return RuntimeMode.PORTABLE
    return RuntimeMode.INSTALLED
