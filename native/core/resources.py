from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .errors import ResourceLoadError
from .paths import PathLayout


@dataclass(frozen=True, slots=True)
class ResourceLayout:
    qml_root: Path
    main_qml: Path
    application_icon: Path


def build_resource_layout(path_layout: PathLayout) -> ResourceLayout:
    """Locate internal resources exclusively below the immutable app root."""
    app_root = path_layout.app_root.resolve()
    qml_root = (app_root / "qml").resolve()
    return ResourceLayout(
        qml_root=qml_root,
        main_qml=(qml_root / "Main.qml").resolve(),
        application_icon=(
            app_root / "resources" / "icons" / "loopnull-music.png"
        ).resolve(),
    )


def validate_resource_layout(layout: ResourceLayout) -> ResourceLayout:
    if not layout.qml_root.is_dir():
        raise ResourceLoadError(
            "The internal QML resource directory is missing: "
            f"{layout.qml_root}. Reinstall or restore the application resources."
        )
    if not layout.main_qml.is_file():
        raise ResourceLoadError(
            "The internal QML entry file is missing: "
            f"{layout.main_qml}. Reinstall or restore the application resources."
        )
    if not layout.application_icon.is_file():
        raise ResourceLoadError(
            "The internal application icon is missing: "
            f"{layout.application_icon}. Reinstall or restore the application resources."
        )
    return layout
