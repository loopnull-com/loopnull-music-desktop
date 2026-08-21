from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path
from typing import Any

from .core.config import BackupPathFactory, load_application_settings
from .core.error_reporting import (
    FatalErrorResult,
    format_exception_traceback,
    install_exception_hook,
    report_fatal_error,
    restore_exception_hook,
)
from .core.errors import ResourceLoadError, SingleInstanceError, StartupError
from .core.logging_setup import (
    LOGGER_NAME,
    configure_application_logging,
    get_active_log_file,
    install_qt_message_handler,
    shutdown_application_logging,
)
from .core.paths import (
    PathLayout,
    build_path_layout,
    default_source_runtime_root,
    ensure_writable_directories,
)
from .core.resources import build_resource_layout, validate_resource_layout
from .core.runtime import (
    RuntimeMode,
    determine_runtime_mode,
    is_frozen_runtime,
    runtime_executable_path,
)

ORGANIZATION_NAME = "LoopNull"
ORGANIZATION_DOMAIN = "loopnull.com"
APPLICATION_NAME = "LoopNull Music"
APPLICATION_VERSION = "0.1.1"

FatalReporter = Callable[..., FatalErrorResult]
EventLoopRunner = Callable[[Any, Any], int]
SingleInstanceFactory = Callable[[Any], Any]


class ApplicationExitCode(IntEnum):
    SUCCESS = 0
    STARTUP_FAILURE = 1
    SINGLE_INSTANCE_FAILURE = 2


@dataclass(frozen=True, slots=True)
class BootstrapOverrides:
    """Narrow dependency injection surface used by native startup tests."""

    app_root: Path | None = None
    runtime_root: Path | None = None
    local_app_data_root: Path | None = None
    invocation_cwd: Path | None = None
    frozen: bool | None = None
    executable: Path | None = None
    event_loop_runner: EventLoopRunner | None = None
    config_backup_path_factory: BackupPathFactory | None = None
    fatal_reporter: FatalReporter = report_fatal_error
    single_instance_factory: SingleInstanceFactory | None = None
    metadata_reader: Any | None = None


def parse_arguments(arguments: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="LoopNull Music native desktop")
    parser.add_argument(
        "--runtime-mode",
        choices=[mode.value for mode in RuntimeMode],
        help="Override automatic source, portable, or installed detection",
    )
    parser.add_argument(
        "--open",
        dest="open_file_groups",
        action="append",
        nargs="+",
        metavar="FILE",
        help="Open one or more supported audio files and begin playback",
    )
    parser.add_argument(
        "launch_arguments",
        nargs="*",
        help="Arguments reserved for future file/folder activation handling",
    )
    options = parser.parse_args(list(arguments))
    options.open_files = [
        value
        for group in (options.open_file_groups or [])
        for value in group
    ]
    del options.open_file_groups
    if options.open_files and options.launch_arguments:
        parser.error("--open cannot be combined with legacy launch arguments")
    return options


def _resolve_runtime_root(
    *,
    frozen: bool,
    executable: Path | None,
    override: Path | None,
) -> Path:
    if override is not None:
        return override.expanduser().resolve()
    if executable is not None:
        return executable.parent.resolve()
    if frozen:
        raise StartupError(
            "The frozen runtime deployment root could not be resolved. "
            "Reinstall or restore the application executable."
        )
    return default_source_runtime_root()


def _log_startup_layout(
    logger: logging.Logger,
    *,
    runtime_mode: RuntimeMode,
    layout: PathLayout,
    log_file: Path,
) -> None:
    logger.info("Runtime mode: %s", runtime_mode.value)
    logger.debug("Application root: %s", layout.app_root)
    logger.debug("Runtime root: %s", layout.runtime_root)
    logger.debug("User data root: %s", layout.user_data_root)
    logger.debug("Log file: %s", log_file)


def _start_application(
    arguments: Sequence[str],
    *,
    overrides: BootstrapOverrides | None = None,
) -> int:
    active_overrides = overrides or BootstrapOverrides()
    coordinator = None
    lifecycle = None
    application_context = None
    desktop_integration = None
    previous_exception_hook = None
    qt_registration = None
    try:
        # Stage 1: CLI and immutable runtime/path state. Directory preparation
        # includes ipc_root but does not read or write formal configuration.
        options = parse_arguments(arguments)
        frozen = (
            is_frozen_runtime()
            if active_overrides.frozen is None
            else active_overrides.frozen
        )
        executable = (
            active_overrides.executable
            if active_overrides.executable is not None
            else runtime_executable_path(frozen=frozen)
        )
        test_root_value = (
            os.environ.get("LOOPNULL_TEST_ROOT")
            if os.environ.get("LOOPNULL_TEST_ACTIVE") == "1"
            else None
        )
        test_runtime_root = (
            None
            if test_root_value is None
            else Path(test_root_value).expanduser().resolve() / "runtime" / "app"
        )
        runtime_root = _resolve_runtime_root(
            frozen=frozen,
            executable=executable,
            override=(
                active_overrides.runtime_root
                if active_overrides.runtime_root is not None
                else test_runtime_root
            ),
        )
        runtime_mode = determine_runtime_mode(
            options.runtime_mode,
            frozen=frozen,
            runtime_root=runtime_root,
        )
        invocation_cwd = (
            Path.cwd()
            if active_overrides.invocation_cwd is None
            else active_overrides.invocation_cwd
        ).expanduser().resolve()
        layout = build_path_layout(
            runtime_mode,
            app_root=active_overrides.app_root,
            runtime_root=runtime_root,
            local_app_data_root=active_overrides.local_app_data_root,
        )
        ensure_writable_directories(layout)

        # Stage 2: both roles need only the one process-wide GUI application and
        # the single-instance primitives. All formal subsystems remain untouched.
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication

        QQuickStyle.setStyle("Basic")
        application = QApplication.instance() or QApplication([sys.argv[0]])
        application.setOrganizationName(ORGANIZATION_NAME)
        application.setOrganizationDomain(ORGANIZATION_DOMAIN)
        application.setApplicationName(APPLICATION_NAME)
        application.setApplicationVersion(APPLICATION_VERSION)

        from .core.ipc_protocol import (
            ACTIVATE_COMMAND,
            OPEN_FILES_COMMAND,
            PROTOCOL_VERSION,
            ActivationRequest,
        )
        from .core.single_instance import (
            InstanceRole,
            SingleInstanceCoordinator,
            build_instance_identity,
        )

        identity = build_instance_identity(
            layout.user_data_root,
            lock_file=layout.instance_lock_file,
        )
        request = ActivationRequest(
            protocol_version=PROTOCOL_VERSION,
            command=(
                OPEN_FILES_COMMAND if options.open_files else ACTIVATE_COMMAND
            ),
            arguments=tuple(
                options.open_files
                if options.open_files
                else options.launch_arguments
            ),
            working_directory=str(invocation_cwd),
        )
        factory = active_overrides.single_instance_factory
        coordinator = (
            SingleInstanceCoordinator(identity)
            if factory is None
            else factory(identity)
        )
        start_result = coordinator.claim_or_forward(request)
        if start_result.role is InstanceRole.SECONDARY:
            return int(ApplicationExitCode.SUCCESS)

        # Stage 3 (primary only): strict settings and settings-driven logging.
        config_result = load_application_settings(
            layout.settings_file,
            backup_path_factory=active_overrides.config_backup_path_factory,
        )
        logging_runtime = configure_application_logging(
            layout.log_root,
            config_result.settings.logging,
            include_console=runtime_mode is RuntimeMode.SOURCE,
        )
        logger = logging_runtime.logger
        if config_result.created:
            logger.info("Default configuration created")
            logger.debug("Configuration path: %s", layout.settings_file)
        elif config_result.recovered:
            logger.info(
                "Default configuration loaded after invalid-file recovery"
            )
            logger.debug("Configuration path: %s", layout.settings_file)
        elif config_result.upgraded:
            logger.info(
                "Configuration upgraded to schema version %s",
                config_result.settings.schema_version,
            )
            logger.debug("Configuration path: %s", layout.settings_file)
        else:
            logger.info("Configuration loaded")
            logger.debug("Configuration path: %s", layout.settings_file)
        if config_result.warning is not None:
            logger.warning(
                "Invalid configuration was preserved and defaults were restored"
            )
            logger.debug(config_result.warning)
        _log_startup_layout(
            logger,
            runtime_mode=runtime_mode,
            layout=layout,
            log_file=logging_runtime.log_file,
        )
        logger.info("Instance scope hash: %s", identity.scope_key)
        logger.info(
            "Primary process lock acquired: server=%s",
            identity.server_name,
        )
        recovered_lock_pid = getattr(coordinator, "recovered_lock_pid", None)
        if recovered_lock_pid is not None:
            logger.warning(
                "Confirmed-dead process lock recovery completed for scope %s "
                "(previous pid=%s)",
                identity.scope_key,
                recovered_lock_pid,
            )

        previous_exception_hook = install_exception_hook(
            logger,
            log_path=logging_runtime.log_file,
            reporter=active_overrides.fatal_reporter,
        )
        qt_registration = install_qt_message_handler(logger.getChild("qt"))

        # Stage 4 (primary only): immutable resources and formal QML.
        resources = validate_resource_layout(build_resource_layout(layout))

        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QIcon
        from PySide6.QtQml import QQmlApplicationEngine

        application_icon = QIcon(str(resources.application_icon))
        if application_icon.isNull():
            raise ResourceLoadError(
                "Qt could not decode the internal application icon: "
                f"{resources.application_icon}. Reinstall or restore the "
                "application resources."
            )
        application.setWindowIcon(application_icon)

        from .core.lifecycle import ApplicationLifecycle, WindowActivator
        from .composition import (
            EXTERNAL_INPUT_CONTROLLER_CONTEXT_PROPERTY,
            FAVORITE_SONGS_MODEL_CONTEXT_PROPERTY,
            FAVORITE_STATUS_CONTEXT_PROPERTY,
            LIBRARY_SUMMARY_CONTEXT_PROPERTY,
            IMPORT_CONTROLLER_CONTEXT_PROPERTY,
            NAVIGATION_CONTROLLER_CONTEXT_PROPERTY,
            PLAYBACK_CONTROLLER_CONTEXT_PROPERTY,
            QUEUE_MODEL_CONTEXT_PROPERTY,
            FAVORITE_ACTIONS_CONTEXT_PROPERTY,
            RECENT_SONGS_MODEL_CONTEXT_PROPERTY,
            TEMPORARY_SONGS_MODEL_CONTEXT_PROPERTY,
            USER_SONGS_MODEL_CONTEXT_PROPERTY,
            UNIFIED_SONGS_MODEL_CONTEXT_PROPERTY,
            create_application_context,
        )

        engine = QQmlApplicationEngine()
        engine.addImportPath(str(resources.qml_root))
        window = config_result.settings.window
        application_context = create_application_context(
            layout,
            invocation_working_directory=invocation_cwd,
            window_settings=window,
            parent=engine,
            logger=logger.getChild("composition"),
            metadata_reader=active_overrides.metadata_reader,
        )
        from .controllers.desktop_integration import (
            DesktopIntegrationController,
        )

        desktop_integration = DesktopIntegrationController(
            application,
            settings_path=layout.settings_file,
            settings=config_result.settings,
            application_icon=application_icon,
            external_input_controller=(
                application_context.external_input_controller
            ),
            playback_item_factory=(
                application_context.playback_item_factory
            ),
            playback_service=application_context.playback_service,
            queue_service=application_context.queue_service,
            queue_coordinator=(
                application_context.queue_playback_coordinator
            ),
            window_state_service=(
                application_context.application_window_state_service
            ),
            import_controller=application_context.import_controller,
            logger=logger.getChild("desktop_integration"),
            parent=engine,
        )
        engine.rootContext().setContextProperty(
            EXTERNAL_INPUT_CONTROLLER_CONTEXT_PROPERTY,
            application_context.external_input_controller,
        )
        engine.rootContext().setContextProperty(
            TEMPORARY_SONGS_MODEL_CONTEXT_PROPERTY,
            application_context.temporary_songs_model,
        )
        engine.rootContext().setContextProperty(
            USER_SONGS_MODEL_CONTEXT_PROPERTY,
            application_context.user_songs_model,
        )
        engine.rootContext().setContextProperty(
            PLAYBACK_CONTROLLER_CONTEXT_PROPERTY,
            application_context.playback_controller,
        )
        engine.rootContext().setContextProperty(
            UNIFIED_SONGS_MODEL_CONTEXT_PROPERTY,
            application_context.unified_songs_model,
        )
        engine.rootContext().setContextProperty(
            NAVIGATION_CONTROLLER_CONTEXT_PROPERTY,
            application_context.navigation_controller,
        )
        engine.rootContext().setContextProperty(
            FAVORITE_SONGS_MODEL_CONTEXT_PROPERTY,
            application_context.favorite_songs_model,
        )
        engine.rootContext().setContextProperty(
            RECENT_SONGS_MODEL_CONTEXT_PROPERTY,
            application_context.recent_songs_model,
        )
        engine.rootContext().setContextProperty(
            LIBRARY_SUMMARY_CONTEXT_PROPERTY,
            application_context.library_summary,
        )
        engine.rootContext().setContextProperty(
            FAVORITE_STATUS_CONTEXT_PROPERTY,
            application_context.favorite_status,
        )
        engine.rootContext().setContextProperty(
            IMPORT_CONTROLLER_CONTEXT_PROPERTY,
            application_context.import_controller,
        )
        engine.rootContext().setContextProperty(
            QUEUE_MODEL_CONTEXT_PROPERTY,
            application_context.queue_model,
        )
        engine.rootContext().setContextProperty(
            FAVORITE_ACTIONS_CONTEXT_PROPERTY,
            application_context.favorite_actions,
        )
        initial_properties: dict[str, object] = {
            "runtimeModeName": runtime_mode.value.title(),
            "applicationVersion": APPLICATION_VERSION,
            "dataLocationLabel": f"应用专用目录（{layout.user_data_root.name}）",
            "initialWindowWidth": window.width,
            "initialWindowHeight": window.height,
            "minimumWindowWidth": window.minimum_width,
            "minimumWindowHeight": window.minimum_height,
            "activationCount": 0,
            "lastActivationArgumentCount": 0,
            "playbackController": (
                application_context.playback_controller
            ),
        }
        initial_properties["navigationController"] = (
            application_context.navigation_controller
        )
        initial_properties.update(
            {
                "desktopIntegrationController": desktop_integration,
                "unifiedSongsModel": application_context.unified_songs_model,
                "userSongsModel": application_context.user_songs_model,
                "temporarySongsModel": application_context.temporary_songs_model,
                "favoriteSongsModel": application_context.favorite_songs_model,
                "recentSongsModel": application_context.recent_songs_model,
                "librarySummary": application_context.library_summary,
                "favoriteStatus": application_context.favorite_status,
                "importController": application_context.import_controller,
                "queueModel": application_context.queue_model,
                "favoriteActions": application_context.favorite_actions,
            }
        )
        engine.setInitialProperties(initial_properties)
        qml_entry = resources.main_qml
        if not qml_entry.is_file():
            raise ResourceLoadError(
                "The selected QML entry file is missing: "
                f"{qml_entry}. Reinstall or restore the application resources."
            )
        engine.load(QUrl.fromLocalFile(str(qml_entry)))
        if not engine.rootObjects():
            raise ResourceLoadError(
                "The selected QML entry file did not create a root object: "
                f"{qml_entry}. Review the formal log for QML diagnostics."
            )

        root_window = engine.rootObjects()[0]
        application_context.application_window_state_service.bind_and_restore(
            root_window
        )
        desktop_integration.bind_window(root_window)
        application_context.navigation_controller.restore_from_last_view()
        application_context.playback_session_service.restore()

        lifecycle = ApplicationLifecycle(
            activation_callback=(
                desktop_integration.process_activation_request
                if desktop_integration is not None
                else application_context.external_input_controller.process_ipc_request
            ),
            activator=WindowActivator(
                restore_callback=(
                    application_context.application_window_state_service.restore_and_activate
                )
            ),
            logger=logger.getChild("lifecycle"),
        )
        lifecycle.bind_window(root_window)
        if request.command == OPEN_FILES_COMMAND and desktop_integration is not None:
            desktop_integration.process_startup_open_files(
                request.arguments,
                working_directory=invocation_cwd,
            )
        elif request.arguments:
            application_context.external_input_controller.process_startup_arguments(
                request.arguments,
                working_directory=invocation_cwd,
            )
        coordinator.start_server(lifecycle.handle_activation_request)

        application.setQuitOnLastWindowClosed(True)
        primary_resources_released = False

        def flush_primary_state() -> None:
            services = (
                (
                    "application window",
                    application_context.application_window_state_service.flush,
                ),
                (
                    "playback session",
                    application_context.playback_session_service.flush,
                ),
            )
            for state_name, flush in services:
                try:
                    flush()
                except Exception:
                    logger.exception(
                        "Final %s state flush raised unexpectedly",
                        state_name,
                    )

        def release_primary_resources() -> None:
            nonlocal primary_resources_released
            if primary_resources_released:
                return
            primary_resources_released = True
            try:
                application_context.playback_service.shutdown()
            except Exception:
                logger.exception(
                    "Final playback resource release raised unexpectedly"
                )
            if desktop_integration is not None:
                try:
                    desktop_integration.shutdown()
                except Exception:
                    logger.exception(
                        "Final desktop integration release raised unexpectedly"
                    )

        application.aboutToQuit.connect(
            application_context.import_controller.shutdown
        )
        application.aboutToQuit.connect(flush_primary_state)
        application.aboutToQuit.connect(release_primary_resources)

        def shutdown() -> None:
            if lifecycle is not None:
                lifecycle.shutdown()
            if coordinator is not None:
                coordinator.close()

        application.aboutToQuit.connect(shutdown)
        logger.info("Formal application QML shell loaded")
        logger.debug("Selected QML entry path: %s", qml_entry)
        logger.info(
            "Temporary input controller/model registered as QML context "
            "properties %s and %s",
            EXTERNAL_INPUT_CONTROLLER_CONTEXT_PROPERTY,
            TEMPORARY_SONGS_MODEL_CONTEXT_PROPERTY,
        )
        logger.info(
            "Permanent user-song model registered as QML context property %s",
            USER_SONGS_MODEL_CONTEXT_PROPERTY,
        )
        logger.info(
            "Playback controller registered as QML context property %s",
            PLAYBACK_CONTROLLER_CONTEXT_PROPERTY,
        )
        runner = active_overrides.event_loop_runner
        exit_code = (
            application.exec()
            if runner is None
            else runner(application, engine)
        )
        if not primary_resources_released:
            flush_primary_state()
            release_primary_resources()
        logger.info("Application event loop exited with code %s", exit_code)
        return int(exit_code)
    finally:
        try:
            cleanups = (
                (
                    "desktop integration",
                    None
                    if desktop_integration is None
                    else desktop_integration.shutdown,
                ),
                (
                    "playback resources",
                    None
                    if application_context is None
                    else application_context.playback_service.shutdown,
                ),
                (
                    "application lifecycle",
                    None if lifecycle is None else lifecycle.shutdown,
                ),
                (
                    "single-instance coordinator",
                    None if coordinator is None else coordinator.close,
                ),
            )
            for cleanup_name, cleanup in cleanups:
                if cleanup is None:
                    continue
                try:
                    cleanup()
                except Exception:
                    logging.getLogger(LOGGER_NAME).exception(
                        "Final %s cleanup raised unexpectedly",
                        cleanup_name,
                    )
        finally:
            try:
                if qt_registration is not None:
                    qt_registration.restore()
            finally:
                if previous_exception_hook is not None:
                    restore_exception_hook(previous_exception_hook)


def run_application(
    arguments: Sequence[str] | None = None,
    *,
    overrides: BootstrapOverrides | None = None,
) -> int:
    active_overrides = overrides or BootstrapOverrides()
    try:
        return _start_application(
            () if arguments is None else arguments,
            overrides=active_overrides,
        )
    except Exception as exc:
        traceback_text = format_exception_traceback(exc)
        log_path = get_active_log_file()
        if log_path is not None:
            logging.getLogger(LOGGER_NAME).critical(
                "Native application startup failed",
                exc_info=(type(exc), exc, exc.__traceback__),
            )
        active_overrides.fatal_reporter(
            exc,
            log_path=log_path,
            traceback_text=traceback_text,
        )
        if isinstance(exc, SingleInstanceError):
            return int(ApplicationExitCode.SINGLE_INSTANCE_FAILURE)
        return int(ApplicationExitCode.STARTUP_FAILURE)
    finally:
        shutdown_application_logging()
