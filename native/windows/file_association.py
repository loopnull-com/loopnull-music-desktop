from __future__ import annotations

import configparser
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol


CONTRACT_PATH: Final = (
    Path(__file__).resolve().parents[1]
    / "resources"
    / "windows-file-association.ini"
)
REGISTRY_BASE: Final = r"Software\Classes"


@dataclass(frozen=True, slots=True)
class FileAssociationContract:
    application_name: str
    executable_name: str
    prog_id: str
    extension: str
    description: str


@dataclass(frozen=True, slots=True)
class RegistryValue:
    key: str
    name: str
    value: str | bytes
    value_type: str = "string"


class RegistryBackend(Protocol):
    def set_value(self, value: RegistryValue) -> None: ...

    def get_value(self, key: str, name: str) -> RegistryValue | None: ...

    def delete_value(self, key: str, name: str) -> None: ...

    def delete_key_if_empty(self, key: str) -> None: ...


def load_file_association_contract(
    path: str | Path = CONTRACT_PATH,
) -> FileAssociationContract:
    source = Path(path).expanduser().resolve()
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    if not parser.read(source, encoding="utf-8"):
        raise FileNotFoundError(f"File-association contract is missing: {source}")
    if parser.sections() != ["FileAssociation"]:
        raise ValueError("File-association contract must contain one section")
    section = parser["FileAssociation"]
    expected = {
        "ApplicationName",
        "ExecutableName",
        "ProgId",
        "Extension",
        "Description",
    }
    if set(section) != expected:
        raise ValueError("File-association contract fields are invalid")
    values = {key: section[key].strip() for key in expected}
    if any(not value for value in values.values()):
        raise ValueError("File-association contract values must not be empty")
    if values["Extension"] != ".mp3":
        raise ValueError("25.11 supports only the .mp3 shell association")
    if "\\" in values["ProgId"] or "/" in values["ProgId"]:
        raise ValueError("ProgId must be one stable registry-key segment")
    return FileAssociationContract(
        application_name=values["ApplicationName"],
        executable_name=values["ExecutableName"],
        prog_id=values["ProgId"],
        extension=values["Extension"],
        description=values["Description"],
    )


def _validated_executable(executable: str | Path) -> Path:
    path = Path(executable).expanduser()
    if not path.is_absolute():
        raise ValueError("executable must be an absolute path")
    rendered = str(path.resolve(strict=False))
    if '"' in rendered:
        raise ValueError("executable path must not contain a quote")
    return Path(rendered)


def build_shell_open_command(executable: str | Path) -> str:
    path = _validated_executable(executable)
    return f'"{path}" --open "%1"'


def build_default_icon_value(executable: str | Path) -> str:
    path = _validated_executable(executable)
    return f'"{path}",0'


def association_registry_values(
    executable: str | Path,
    *,
    contract: FileAssociationContract | None = None,
) -> tuple[RegistryValue, ...]:
    active = contract or load_file_association_contract()
    command = build_shell_open_command(executable)
    icon = build_default_icon_value(executable)
    application_key = rf"Applications\{active.executable_name}"
    return (
        RegistryValue(active.prog_id, "", active.description),
        RegistryValue(rf"{active.prog_id}\DefaultIcon", "", icon),
        RegistryValue(rf"{active.prog_id}\shell", "", "open"),
        RegistryValue(
            rf"{active.prog_id}\shell\open",
            "FriendlyAppName",
            active.application_name,
        ),
        RegistryValue(
            rf"{active.prog_id}\shell\open",
            "MultiSelectModel",
            "Player",
        ),
        RegistryValue(
            rf"{active.prog_id}\shell\open\command",
            "",
            command,
        ),
        RegistryValue(application_key, "FriendlyAppName", active.application_name),
        RegistryValue(
            rf"{application_key}\SupportedTypes",
            active.extension,
            "",
        ),
        RegistryValue(
            rf"{application_key}\shell\open",
            "MultiSelectModel",
            "Player",
        ),
        RegistryValue(
            rf"{application_key}\shell\open\command",
            "",
            command,
        ),
        RegistryValue(
            rf"{active.extension}\OpenWithProgids",
            active.prog_id,
            b"",
            "none",
        ),
    )


def register_file_association(
    executable: str | Path,
    *,
    backend: RegistryBackend | None = None,
    contract: FileAssociationContract | None = None,
) -> None:
    active_backend = backend or WinRegistryBackend()
    for value in association_registry_values(executable, contract=contract):
        active_backend.set_value(value)


def unregister_file_association(
    executable: str | Path,
    *,
    backend: RegistryBackend | None = None,
    contract: FileAssociationContract | None = None,
) -> None:
    active_backend = backend or WinRegistryBackend()
    values = association_registry_values(executable, contract=contract)
    for expected in reversed(values):
        current = active_backend.get_value(expected.key, expected.name)
        if current == expected:
            active_backend.delete_value(expected.key, expected.name)
    keys = sorted(
        {value.key for value in values}
        | {
            parent
            for value in values
            for parent in _registry_parents(value.key)
            if parent.startswith(values[0].key)
            or parent.startswith("Applications\\")
        },
        key=lambda key: key.count("\\"),
        reverse=True,
    )
    for key in keys:
        active_backend.delete_key_if_empty(key)


def _registry_parents(key: str) -> tuple[str, ...]:
    parts = key.split("\\")
    return tuple("\\".join(parts[:index]) for index in range(1, len(parts)))


class WinRegistryBackend:
    r"""Per-user HKCU\Software\Classes backend; never touches UserChoice."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("Windows registry integration requires Windows")
        import winreg

        self._winreg = winreg

    def _path(self, key: str) -> str:
        return rf"{REGISTRY_BASE}\{key}"

    def set_value(self, value: RegistryValue) -> None:
        kind = {
            "string": self._winreg.REG_SZ,
            "none": self._winreg.REG_NONE,
        }.get(value.value_type)
        if kind is None:
            raise ValueError(f"Unsupported registry value type: {value.value_type}")
        with self._winreg.CreateKeyEx(
            self._winreg.HKEY_CURRENT_USER,
            self._path(value.key),
            0,
            self._winreg.KEY_READ | self._winreg.KEY_WRITE,
        ) as handle:
            self._winreg.SetValueEx(handle, value.name, 0, kind, value.value)

    def get_value(self, key: str, name: str) -> RegistryValue | None:
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_CURRENT_USER,
                self._path(key),
                0,
                self._winreg.KEY_READ,
            ) as handle:
                value, kind = self._winreg.QueryValueEx(handle, name)
        except FileNotFoundError:
            return None
        if kind == self._winreg.REG_NONE:
            value_type = "none"
            if value is None:
                value = b""
        elif kind == self._winreg.REG_SZ:
            value_type = "string"
        else:
            value_type = f"registry:{kind}"
        return RegistryValue(key, name, value, value_type)

    def delete_value(self, key: str, name: str) -> None:
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_CURRENT_USER,
                self._path(key),
                0,
                self._winreg.KEY_SET_VALUE,
            ) as handle:
                self._winreg.DeleteValue(handle, name)
        except FileNotFoundError:
            return

    def delete_key_if_empty(self, key: str) -> None:
        try:
            self._winreg.DeleteKey(
                self._winreg.HKEY_CURRENT_USER,
                self._path(key),
            )
        except (FileNotFoundError, OSError):
            return
