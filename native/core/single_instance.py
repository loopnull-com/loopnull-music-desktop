from __future__ import annotations

import hashlib
import logging
import ntpath
import os
import socket as network_socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Final

from .errors import IpcProtocolError, SingleInstanceError
from .ipc_protocol import (
    ACCEPTED_STATUS,
    FRAME_HEADER_SIZE,
    MAX_FRAME_SIZE,
    ActivationRequest,
    ActivationResponse,
    accepted_response,
    decode_available_frames,
    encode_request,
    encode_response,
    parse_request_payload,
    parse_response_payload,
    rejected_response,
)

SERVER_NAME_PREFIX: Final = "loopnull-music-"
SERVER_HASH_LENGTH: Final = 32
LOCK_STALE_TIME_MS: Final = 0


@dataclass(frozen=True, slots=True)
class InstanceIdentity:
    scope_key: str
    server_name: str
    lock_file: Path


class InstanceRole(Enum):
    PRIMARY = "primary"
    SECONDARY = "secondary"


@dataclass(frozen=True, slots=True)
class InstanceStartResult:
    role: InstanceRole
    forwarded: bool


@dataclass(frozen=True, slots=True)
class SingleInstanceTimeouts:
    connect_ms: int = 250
    write_ms: int = 1_000
    response_ms: int = 1_000
    retry_interval_ms: int = 50
    overall_ms: int = 5_000

    def __post_init__(self) -> None:
        for field_name in (
            "connect_ms",
            "write_ms",
            "response_ms",
            "retry_interval_ms",
            "overall_ms",
        ):
            if getattr(self, field_name) <= 0:
                raise ValueError(f"{field_name} must be positive")


class CallbackSignal:
    """Small signal surface that keeps this module importable without Qt."""

    def __init__(self) -> None:
        self._callbacks: list[Callable[[ActivationRequest], None]] = []

    def connect(self, callback: Callable[[ActivationRequest], None]) -> None:
        if callback not in self._callbacks:
            self._callbacks.append(callback)

    def emit(self, request: ActivationRequest) -> None:
        for callback in tuple(self._callbacks):
            callback(request)


class _ForwardAttemptError(Exception):
    def __init__(
        self,
        stage: str,
        detail: str,
        *,
        endpoint_unavailable: bool,
    ) -> None:
        super().__init__(detail)
        self.stage = stage
        self.detail = detail
        self.endpoint_unavailable = endpoint_unavailable


def _canonical_scope_text(
    user_data_root: str | Path,
    *,
    platform_name: str | None = None,
) -> str:
    resolved = str(Path(user_data_root).expanduser().resolve())
    active_platform = sys.platform if platform_name is None else platform_name
    if active_platform.startswith("win") or os.name == "nt":
        return ntpath.normcase(resolved)
    return os.path.normcase(resolved)


def build_instance_identity(
    user_data_root: str | Path,
    *,
    lock_file: str | Path | None = None,
    platform_name: str | None = None,
) -> InstanceIdentity:
    resolved_root = Path(user_data_root).expanduser().resolve()
    canonical = _canonical_scope_text(
        resolved_root,
        platform_name=platform_name,
    )
    scope_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    resolved_lock_file = (
        (resolved_root / "ipc" / "loopnull-music.lock").resolve()
        if lock_file is None
        else Path(lock_file).expanduser().resolve()
    )
    return InstanceIdentity(
        scope_key=scope_key,
        server_name=f"{SERVER_NAME_PREFIX}{scope_key[:SERVER_HASH_LENGTH]}",
        lock_file=resolved_lock_file,
    )


def _windows_pid_is_running(pid: int) -> bool | None:
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE
    get_exit_code = kernel32.GetExitCodeProcess
    get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    get_exit_code.restype = wintypes.BOOL
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    handle = open_process(process_query_limited_information, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:  # ERROR_INVALID_PARAMETER: no such process.
            return False
        return None
    try:
        exit_code = wintypes.DWORD()
        if not get_exit_code(handle, ctypes.byref(exit_code)):
            return None
        return exit_code.value == still_active
    finally:
        close_handle(handle)


def _pid_is_running(pid: int) -> bool | None:
    if pid <= 0:
        return False
    if os.name == "nt":
        return _windows_pid_is_running(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


class SingleInstanceCoordinator:
    """Own the authoritative process lock and the local activation transport."""

    def __init__(
        self,
        identity: InstanceIdentity,
        *,
        timeouts: SingleInstanceTimeouts | None = None,
        logger: logging.Logger | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        pid_is_running: Callable[[int], bool | None] = _pid_is_running,
    ) -> None:
        from PySide6.QtCore import QLockFile

        self.identity = identity
        self.timeouts = timeouts or SingleInstanceTimeouts()
        self.logger = logger or logging.getLogger(
            "loopnull_music.single_instance"
        )
        self.activationRequested = CallbackSignal()
        self._clock = clock
        self._sleeper = sleeper
        self._pid_is_running = pid_is_running
        self._lock = QLockFile(str(identity.lock_file))
        # A live lock is never expired merely because the application has been
        # running for a long time. QLockFile may still recover a lock whose PID
        # is positively known to be gone; an explicit guarded fallback below
        # handles platforms where that automatic check is insufficient.
        self._lock.setStaleLockTime(LOCK_STALE_TIME_MS)
        self._owns_lock = False
        self._role: InstanceRole | None = None
        self._server: Any | None = None
        self._active_sockets: set[Any] = set()
        self._buffers: dict[Any, bytearray] = {}
        self._responded_sockets: set[Any] = set()
        self._activation_handler: (
            Callable[[ActivationRequest], bool | None] | None
        ) = None
        self._recovered_lock_pid: int | None = None
        self._closed = False

    @property
    def role(self) -> InstanceRole | None:
        return self._role

    @property
    def owns_lock(self) -> bool:
        return self._owns_lock

    @property
    def is_listening(self) -> bool:
        return bool(self._server is not None and self._server.isListening())

    @property
    def active_socket_count(self) -> int:
        return len(self._active_sockets)

    @property
    def server_socket_options(self) -> Any | None:
        if self._server is None:
            return None
        return self._server.socketOptions()

    @property
    def recovered_lock_pid(self) -> int | None:
        return self._recovered_lock_pid

    def _confirmed_dead_lock_info(self) -> tuple[int, str] | None:
        try:
            lock_info = self._lock.getLockInfo()
        except Exception:
            return None
        if len(lock_info) != 3:
            return None
        pid, hostname, application_name = lock_info
        local_hostname = network_socket.gethostname()
        if hostname and hostname.casefold() != local_hostname.casefold():
            return None
        if self._pid_is_running(int(pid)) is not False:
            return None
        return int(pid), str(application_name)

    def _try_lock(self) -> bool:
        from PySide6.QtCore import QLockFile

        if self._owns_lock:
            return True
        dead_lock_info = (
            self._confirmed_dead_lock_info()
            if self.identity.lock_file.exists()
            else None
        )
        if self._lock.tryLock(0):
            self._owns_lock = True
            self._role = InstanceRole.PRIMARY
            if dead_lock_info is not None:
                self._recovered_lock_pid = dead_lock_info[0]
                self.logger.warning(
                    "Qt recovered a confirmed-dead process lock for scope %s "
                    "(pid=%s, application=%s)",
                    self.identity.scope_key,
                    dead_lock_info[0],
                    dead_lock_info[1],
                )
            self.logger.info(
                "Primary process lock acquired for instance scope %s",
                self.identity.scope_key,
            )
            return True
        if self._lock.error() == QLockFile.LockError.PermissionError:
            raise SingleInstanceError(
                "Process-lock stage failed for server "
                f"{self.identity.server_name}; lock file "
                f"{self.identity.lock_file} is not writable"
            )
        return False

    def _recover_confirmed_dead_lock(self) -> bool:
        dead_lock_info = self._confirmed_dead_lock_info()
        if dead_lock_info is None:
            return False
        pid, application_name = dead_lock_info
        removed = self._lock.removeStaleLockFile()
        if removed:
            self._recovered_lock_pid = pid
            self.logger.warning(
                "Recovered confirmed-dead process lock for scope %s "
                "(pid=%s, application=%s)",
                self.identity.scope_key,
                pid,
                application_name,
            )
        return bool(removed)

    def claim_or_forward(
        self,
        request: ActivationRequest,
    ) -> InstanceStartResult:
        if self._closed:
            raise SingleInstanceError(
                "Single-instance coordinator is already closed"
            )
        deadline = self._clock() + (self.timeouts.overall_ms / 1_000)
        attempt_count = 0
        last_failure = "no connection attempt was completed"
        last_stage = "process-lock"
        while True:
            if self._try_lock():
                return InstanceStartResult(
                    role=InstanceRole.PRIMARY,
                    forwarded=False,
                )

            attempt_count += 1
            try:
                response = self._forward_once(request, deadline=deadline)
            except _ForwardAttemptError as exc:
                last_stage = exc.stage
                last_failure = exc.detail
                if exc.endpoint_unavailable:
                    self._recover_confirmed_dead_lock()
            else:
                if response.status == ACCEPTED_STATUS:
                    self._role = InstanceRole.SECONDARY
                    return InstanceStartResult(
                        role=InstanceRole.SECONDARY,
                        forwarded=True,
                    )
                raise SingleInstanceError(
                    "IPC response stage rejected activation for server "
                    f"{self.identity.server_name} after {attempt_count} attempt(s): "
                    f"{response.error_code}: {response.message}"
                )

            remaining = deadline - self._clock()
            if remaining <= 0:
                raise SingleInstanceError(
                    "Single-instance forwarding deadline expired during "
                    f"{last_stage} for server {self.identity.server_name}; "
                    f"lock={self.identity.lock_file}; attempts={attempt_count}; "
                    f"last error={last_failure}"
                )
            self._sleeper(
                min(self.timeouts.retry_interval_ms / 1_000, remaining)
            )

    def _forward_once(
        self,
        request: ActivationRequest,
        *,
        deadline: float,
    ) -> ActivationResponse:
        from PySide6.QtNetwork import QLocalSocket

        local_socket = QLocalSocket()
        try:
            local_socket.connectToServer(self.identity.server_name)
            connect_timeout = self._bounded_timeout(
                self.timeouts.connect_ms,
                deadline,
            )
            if connect_timeout <= 0 or not local_socket.waitForConnected(
                connect_timeout
            ):
                raise _ForwardAttemptError(
                    "connect",
                    local_socket.errorString(),
                    endpoint_unavailable=True,
                )

            frame = encode_request(request)
            accepted_bytes = local_socket.write(frame)
            if accepted_bytes != len(frame):
                raise _ForwardAttemptError(
                    "write",
                    (
                        f"QLocalSocket accepted {accepted_bytes} of "
                        f"{len(frame)} bytes: {local_socket.errorString()}"
                    ),
                    endpoint_unavailable=False,
                )
            while local_socket.bytesToWrite() > 0:
                write_timeout = self._bounded_timeout(
                    self.timeouts.write_ms,
                    deadline,
                )
                write_completed = (
                    write_timeout > 0
                    and local_socket.waitForBytesWritten(write_timeout)
                )
                if (
                    not write_completed
                    and local_socket.bytesToWrite() > 0
                ):
                    raise _ForwardAttemptError(
                        "write",
                        local_socket.errorString(),
                        endpoint_unavailable=False,
                    )

            response_deadline = min(
                deadline,
                self._clock() + (self.timeouts.response_ms / 1_000),
            )
            received = bytearray()
            while True:
                if local_socket.bytesAvailable() > 0:
                    received.extend(bytes(local_socket.readAll()))
                    try:
                        frames, remaining = decode_available_frames(bytes(received))
                    except IpcProtocolError as exc:
                        raise _ForwardAttemptError(
                            "response-parse",
                            str(exc),
                            endpoint_unavailable=False,
                        ) from exc
                    if frames:
                        if len(frames) != 1 or remaining:
                            raise _ForwardAttemptError(
                                "response-parse",
                                "Primary returned more than one IPC frame",
                                endpoint_unavailable=False,
                            )
                        try:
                            return parse_response_payload(frames[0])
                        except IpcProtocolError as exc:
                            raise _ForwardAttemptError(
                                "response-parse",
                                str(exc),
                                endpoint_unavailable=False,
                            ) from exc

                read_timeout = self._bounded_timeout(
                    int(max(0, (response_deadline - self._clock()) * 1_000)),
                    response_deadline,
                )
                if read_timeout <= 0:
                    raise _ForwardAttemptError(
                        "response-wait",
                        local_socket.errorString() or "response timeout",
                        endpoint_unavailable=False,
                    )
                if not local_socket.waitForReadyRead(read_timeout):
                    if local_socket.bytesAvailable() > 0:
                        continue
                    raise _ForwardAttemptError(
                        "response-wait",
                        local_socket.errorString() or "response timeout",
                        endpoint_unavailable=False,
                    )
        finally:
            local_socket.abort()
            local_socket.close()

    def _bounded_timeout(self, preferred_ms: int, deadline: float) -> int:
        remaining_ms = int(max(0, (deadline - self._clock()) * 1_000))
        return min(preferred_ms, remaining_ms)

    def start_server(
        self,
        activation_handler: (
            Callable[[ActivationRequest], bool | None] | None
        ) = None,
    ) -> None:
        from PySide6.QtNetwork import QLocalServer

        if not self._owns_lock or self._role is not InstanceRole.PRIMARY:
            raise SingleInstanceError(
                "Local-server listen stage requires the authoritative process lock "
                f"for {self.identity.server_name}"
            )
        if self.is_listening:
            return
        self._activation_handler = activation_handler
        # This is intentionally permitted only while this process owns the
        # authoritative lock, so a live primary's endpoint cannot be removed.
        QLocalServer.removeServer(self.identity.server_name)
        server = QLocalServer()
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        server.newConnection.connect(self._accept_pending_connections)
        self._server = server
        if not server.listen(self.identity.server_name):
            error_detail = (
                f"serverError={server.serverError()}; "
                f"errorString={server.errorString()}"
            )
            self.close()
            raise SingleInstanceError(
                "Local-server listen stage failed for "
                f"{self.identity.server_name}; lock={self.identity.lock_file}; "
                f"{error_detail}"
            )
        self.logger.info(
            "Local activation server listening for scope %s as %s",
            self.identity.scope_key,
            self.identity.server_name,
        )

    def _accept_pending_connections(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            local_socket = self._server.nextPendingConnection()
            if local_socket is None:
                continue
            local_socket.setReadBufferSize(MAX_FRAME_SIZE + FRAME_HEADER_SIZE)
            self._active_sockets.add(local_socket)
            self._buffers[local_socket] = bytearray()
            local_socket.readyRead.connect(
                lambda socket=local_socket: self._read_socket(socket)
            )
            local_socket.disconnected.connect(
                lambda socket=local_socket: self._socket_disconnected(socket)
            )
            if local_socket.bytesAvailable() > 0:
                self._read_socket(local_socket)

    def _read_socket(self, local_socket: Any) -> None:
        if (
            local_socket not in self._active_sockets
            or local_socket in self._responded_sockets
        ):
            return
        buffer = self._buffers[local_socket]
        buffer.extend(bytes(local_socket.readAll()))
        try:
            frames, remaining = decode_available_frames(bytes(buffer))
            if not frames:
                return
            if len(frames) != 1 or remaining:
                raise IpcProtocolError(
                    "Exactly one activation frame is allowed per connection"
                )
            request = parse_request_payload(frames[0])
            accepted = True
            if self._activation_handler is not None:
                accepted = self._activation_handler(request) is not False
            if not accepted:
                self._send_response(
                    local_socket,
                    rejected_response(
                        "activation_backlog_full",
                        "The primary instance cannot queue another activation",
                    ),
                )
                return
            self.logger.info(
                "Activation request received with %s argument(s)",
                len(request.arguments),
            )
            self.logger.debug(
                "Activation request arguments=%r; working_directory=%r",
                request.arguments,
                request.working_directory,
            )
            self.activationRequested.emit(request)
            self._send_response(local_socket, accepted_response())
        except IpcProtocolError as exc:
            self.logger.warning("Rejected invalid activation request: %s", exc)
            self._send_response(
                local_socket,
                rejected_response("invalid_request", str(exc)),
            )
        except Exception:
            self.logger.exception("Activation handler failed")
            self._send_response(
                local_socket,
                rejected_response(
                    "activation_handler_failed",
                    "The primary instance could not accept the activation",
                ),
            )

    def _send_response(
        self,
        local_socket: Any,
        response: ActivationResponse,
    ) -> None:
        if local_socket in self._responded_sockets:
            return
        self._responded_sockets.add(local_socket)
        local_socket.write(encode_response(response))
        local_socket.flush()
        local_socket.disconnectFromServer()

    def _socket_disconnected(self, local_socket: Any) -> None:
        if (
            local_socket in self._active_sockets
            and local_socket not in self._responded_sockets
        ):
            buffer = bytes(self._buffers.get(local_socket, b""))
            try:
                decode_available_frames(buffer, final=True)
            except IpcProtocolError as exc:
                self.logger.warning(
                    "Activation client disconnected with an incomplete frame: %s",
                    exc,
                )
        self._active_sockets.discard(local_socket)
        self._buffers.pop(local_socket, None)
        self._responded_sockets.discard(local_socket)
        local_socket.deleteLater()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for local_socket in tuple(self._active_sockets):
            try:
                local_socket.abort()
                local_socket.close()
                local_socket.deleteLater()
            except RuntimeError:
                pass
        self._active_sockets.clear()
        self._buffers.clear()
        self._responded_sockets.clear()
        if self._server is not None:
            was_listening = self._server.isListening()
            self._server.close()
            if self._owns_lock:
                from PySide6.QtNetwork import QLocalServer

                QLocalServer.removeServer(self.identity.server_name)
            self._server.deleteLater()
            self._server = None
            if was_listening:
                self.logger.info(
                    "Local activation server closed for scope %s",
                    self.identity.scope_key,
                )
        if self._owns_lock:
            self._lock.unlock()
            self._owns_lock = False
            self.logger.info(
                "Primary process lock released for scope %s",
                self.identity.scope_key,
            )
