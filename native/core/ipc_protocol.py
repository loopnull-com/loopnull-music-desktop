from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Any, Final

from .errors import IpcProtocolError

PROTOCOL_VERSION: Final = 1
ACTIVATE_COMMAND: Final = "activate"
OPEN_FILES_COMMAND: Final = "open_files"
SUPPORTED_COMMANDS: Final = frozenset({ACTIVATE_COMMAND, OPEN_FILES_COMMAND})
ACCEPTED_STATUS: Final = "accepted"
REJECTED_STATUS: Final = "rejected"

FRAME_HEADER_SIZE: Final = 4
MAX_FRAME_SIZE: Final = 65_536
MAX_ARGUMENTS: Final = 256
MAX_ARGUMENT_LENGTH: Final = 32_768
MAX_WORKING_DIRECTORY_LENGTH: Final = 32_768
MAX_ERROR_CODE_LENGTH: Final = 128
MAX_MESSAGE_LENGTH: Final = 2_048

_REQUEST_FIELDS: Final = frozenset(
    {
        "protocol_version",
        "command",
        "arguments",
        "working_directory",
    }
)
_RESPONSE_FIELDS: Final = frozenset(
    {
        "protocol_version",
        "status",
        "error_code",
        "message",
    }
)


@dataclass(frozen=True, slots=True)
class ActivationRequest:
    protocol_version: int
    command: str
    arguments: tuple[str, ...]
    working_directory: str


@dataclass(frozen=True, slots=True)
class ActivationResponse:
    protocol_version: int
    status: str
    error_code: str | None
    message: str | None


def accepted_response() -> ActivationResponse:
    return ActivationResponse(
        protocol_version=PROTOCOL_VERSION,
        status=ACCEPTED_STATUS,
        error_code=None,
        message=None,
    )


def rejected_response(error_code: str, message: str) -> ActivationResponse:
    if not isinstance(error_code, str) or not error_code:
        raise ValueError("A rejected response requires a non-empty error code")
    if not isinstance(message, str) or not message:
        raise ValueError("A rejected response requires a non-empty message")
    return ActivationResponse(
        protocol_version=PROTOCOL_VERSION,
        status=REJECTED_STATUS,
        error_code=error_code[:MAX_ERROR_CODE_LENGTH],
        message=message[:MAX_MESSAGE_LENGTH],
    )


def _require_exact_fields(
    document: dict[str, Any],
    expected: frozenset[str],
    *,
    model_name: str,
) -> None:
    actual = frozenset(document)
    if actual == expected:
        return
    missing = sorted(expected - actual)
    unknown = sorted(actual - expected)
    details: list[str] = []
    if missing:
        details.append(f"missing fields: {', '.join(missing)}")
    if unknown:
        details.append(f"unknown fields: {', '.join(unknown)}")
    raise IpcProtocolError(f"Invalid {model_name} fields ({'; '.join(details)})")


def _load_json_object(payload: bytes) -> dict[str, Any]:
    try:
        text = payload.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise IpcProtocolError("IPC payload is not valid UTF-8") from exc
    try:
        document = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise IpcProtocolError("IPC payload is not valid JSON") from exc
    if not isinstance(document, dict):
        raise IpcProtocolError("IPC JSON top level must be an object")
    return document


def _validate_protocol_version(value: Any) -> int:
    if type(value) is not int:
        raise IpcProtocolError("protocol_version must be an integer")
    if value != PROTOCOL_VERSION:
        raise IpcProtocolError(
            f"Unsupported IPC protocol_version {value}; expected {PROTOCOL_VERSION}"
        )
    return value


def _validate_bounded_string(
    value: Any,
    *,
    field_name: str,
    maximum: int,
    allow_empty: bool = True,
) -> str:
    if not isinstance(value, str):
        raise IpcProtocolError(f"{field_name} must be a string")
    if not allow_empty and not value:
        raise IpcProtocolError(f"{field_name} must not be empty")
    if len(value) > maximum:
        raise IpcProtocolError(
            f"{field_name} exceeds the {maximum}-character limit"
        )
    return value


def request_to_payload(request: ActivationRequest) -> bytes:
    validated = parse_request_payload(
        json.dumps(
            {
                "protocol_version": request.protocol_version,
                "command": request.command,
                "arguments": list(request.arguments),
                "working_directory": request.working_directory,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    return json.dumps(
        {
            "protocol_version": validated.protocol_version,
            "command": validated.command,
            "arguments": list(validated.arguments),
            "working_directory": validated.working_directory,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def response_to_payload(response: ActivationResponse) -> bytes:
    validated = parse_response_payload(
        json.dumps(
            {
                "protocol_version": response.protocol_version,
                "status": response.status,
                "error_code": response.error_code,
                "message": response.message,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    return json.dumps(
        {
            "protocol_version": validated.protocol_version,
            "status": validated.status,
            "error_code": validated.error_code,
            "message": validated.message,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def parse_request_payload(payload: bytes) -> ActivationRequest:
    document = _load_json_object(payload)
    _require_exact_fields(document, _REQUEST_FIELDS, model_name="activation request")
    version = _validate_protocol_version(document["protocol_version"])
    command = _validate_bounded_string(
        document["command"],
        field_name="command",
        maximum=64,
        allow_empty=False,
    )
    if command not in SUPPORTED_COMMANDS:
        raise IpcProtocolError(
            f"Unsupported IPC command {command!r}; expected one of "
            f"{sorted(SUPPORTED_COMMANDS)!r}"
        )
    raw_arguments = document["arguments"]
    if not isinstance(raw_arguments, list):
        raise IpcProtocolError("arguments must be an array")
    if command == OPEN_FILES_COMMAND and not raw_arguments:
        raise IpcProtocolError("open_files requires at least one argument")
    if len(raw_arguments) > MAX_ARGUMENTS:
        raise IpcProtocolError(
            f"arguments exceeds the {MAX_ARGUMENTS}-item limit"
        )
    arguments = tuple(
        _validate_bounded_string(
            argument,
            field_name=f"arguments[{index}]",
            maximum=MAX_ARGUMENT_LENGTH,
        )
        for index, argument in enumerate(raw_arguments)
    )
    working_directory = _validate_bounded_string(
        document["working_directory"],
        field_name="working_directory",
        maximum=MAX_WORKING_DIRECTORY_LENGTH,
    )
    return ActivationRequest(
        protocol_version=version,
        command=command,
        arguments=arguments,
        working_directory=working_directory,
    )


def parse_response_payload(payload: bytes) -> ActivationResponse:
    document = _load_json_object(payload)
    _require_exact_fields(document, _RESPONSE_FIELDS, model_name="activation response")
    version = _validate_protocol_version(document["protocol_version"])
    status = _validate_bounded_string(
        document["status"],
        field_name="status",
        maximum=32,
        allow_empty=False,
    )
    error_code = document["error_code"]
    message = document["message"]
    if status == ACCEPTED_STATUS:
        if error_code is not None or message is not None:
            raise IpcProtocolError(
                "An accepted response must have null error_code and message"
            )
    elif status == REJECTED_STATUS:
        error_code = _validate_bounded_string(
            error_code,
            field_name="error_code",
            maximum=MAX_ERROR_CODE_LENGTH,
            allow_empty=False,
        )
        message = _validate_bounded_string(
            message,
            field_name="message",
            maximum=MAX_MESSAGE_LENGTH,
            allow_empty=False,
        )
    else:
        raise IpcProtocolError(f"Unsupported IPC response status {status!r}")
    return ActivationResponse(
        protocol_version=version,
        status=status,
        error_code=error_code,
        message=message,
    )


def frame_payload(payload: bytes) -> bytes:
    size = len(payload)
    if size > MAX_FRAME_SIZE:
        raise IpcProtocolError(
            f"IPC payload exceeds the {MAX_FRAME_SIZE}-byte frame limit"
        )
    return struct.pack(">I", size) + payload


def encode_request(request: ActivationRequest) -> bytes:
    return frame_payload(request_to_payload(request))


def encode_response(response: ActivationResponse) -> bytes:
    return frame_payload(response_to_payload(response))


def decode_available_frames(
    data: bytes,
    *,
    final: bool = False,
) -> tuple[tuple[bytes, ...], bytes]:
    """Return all complete payloads and the unconsumed partial-frame bytes."""
    frames: list[bytes] = []
    offset = 0
    total = len(data)
    while total - offset >= FRAME_HEADER_SIZE:
        payload_size = struct.unpack_from(">I", data, offset)[0]
        if payload_size > MAX_FRAME_SIZE:
            raise IpcProtocolError(
                f"IPC frame announces {payload_size} bytes; "
                f"maximum is {MAX_FRAME_SIZE}"
            )
        frame_end = offset + FRAME_HEADER_SIZE + payload_size
        if total < frame_end:
            break
        frames.append(data[offset + FRAME_HEADER_SIZE : frame_end])
        offset = frame_end
    remaining = data[offset:]
    if final and remaining:
        if len(remaining) < FRAME_HEADER_SIZE:
            raise IpcProtocolError("IPC connection ended with a partial frame header")
        raise IpcProtocolError("IPC connection ended with a partial frame payload")
    return tuple(frames), remaining
