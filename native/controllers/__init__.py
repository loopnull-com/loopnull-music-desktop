"""Controller package boundary for formal native QML actions."""

from .desktop_integration import (
    DesktopIntegrationController,
    QtSystemTrayAdapter,
)

from .external_input import (
    FILE_DIALOG_FILTER,
    ExternalInputController,
    FileDialogAdapter,
    NativeFileDialogAdapter,
)
from .navigation import (
    DEFAULT_NAVIGATION_KEY,
    FORMAL_NAVIGATION_KEYS,
    NavigationController,
)
from .import_controller import (
    IMPORT_FILE_DIALOG_FILTER,
    ImportController,
    ImportDialogAdapter,
    NativeImportDialogAdapter,
)
from .playback import PlaybackController, PlaybackControllerErrorCode
from .favorite_actions import FavoriteActionAdapter

__all__ = [
    "DEFAULT_NAVIGATION_KEY",
    "DesktopIntegrationController",
    "ExternalInputController",
    "FavoriteActionAdapter",
    "FILE_DIALOG_FILTER",
    "FileDialogAdapter",
    "FORMAL_NAVIGATION_KEYS",
    "IMPORT_FILE_DIALOG_FILTER",
    "ImportController",
    "ImportDialogAdapter",
    "NativeFileDialogAdapter",
    "NativeImportDialogAdapter",
    "NavigationController",
    "PlaybackController",
    "PlaybackControllerErrorCode",
    "QtSystemTrayAdapter",
]
