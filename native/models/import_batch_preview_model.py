from __future__ import annotations

from dataclasses import replace
from enum import IntEnum
from typing import Final

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    Property,
    Signal,
    Slot,
    Qt,
)

from native.domain.user_import_workflow import (
    ImportPreviewItem,
    ImportPreviewStatus,
)


class ImportPreviewRole(IntEnum):
    FILE_NAME = int(Qt.ItemDataRole.UserRole) + 1
    TITLE = FILE_NAME + 1
    ARTIST = TITLE + 1
    ALBUM = ARTIST + 1
    DURATION = ALBUM + 1
    FORMAT = DURATION + 1
    MODE = FORMAT + 1
    STATUS = MODE + 1
    STATUS_LABEL = STATUS + 1
    DUPLICATE = STATUS_LABEL + 1
    IMPORTABLE = DUPLICATE + 1
    INCLUDED = IMPORTABLE + 1
    REASON = INCLUDED + 1


_ROLE_NAMES: Final = {
    ImportPreviewRole.FILE_NAME: b"fileName",
    ImportPreviewRole.TITLE: b"title",
    ImportPreviewRole.ARTIST: b"artist",
    ImportPreviewRole.ALBUM: b"album",
    ImportPreviewRole.DURATION: b"duration",
    ImportPreviewRole.FORMAT: b"formatName",
    ImportPreviewRole.MODE: b"modeLabel",
    ImportPreviewRole.STATUS: b"status",
    ImportPreviewRole.STATUS_LABEL: b"statusLabel",
    ImportPreviewRole.DUPLICATE: b"duplicate",
    ImportPreviewRole.IMPORTABLE: b"importable",
    ImportPreviewRole.INCLUDED: b"included",
    ImportPreviewRole.REASON: b"reason",
}

_STATUS_LABELS: Final = {
    ImportPreviewStatus.WAITING: "等待检查",
    ImportPreviewStatus.CHECKING: "检查中",
    ImportPreviewStatus.IMPORTABLE: "可导入",
    ImportPreviewStatus.LIBRARY_DUPLICATE: "已存在",
    ImportPreviewStatus.BATCH_DUPLICATE: "同批重复",
    ImportPreviewStatus.UNSUPPORTED_FORMAT: "格式不支持",
    ImportPreviewStatus.UNREADABLE: "文件不可读",
    ImportPreviewStatus.METADATA_FAILED: "元数据解析失败",
    ImportPreviewStatus.INVALID_PATH: "路径无效",
    ImportPreviewStatus.CHECK_FAILED: "检查失败",
}


class ImportBatchPreviewModel(QAbstractListModel):
    countChanged = Signal()
    includedImportableCountChanged = Signal()

    def __init__(self, *, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._items: list[ImportPreviewItem] = []

    def roleNames(self) -> dict[int, bytes]:
        return {int(role): name for role, name in _ROLE_NAMES.items()}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._items)

    def data(
        self,
        index: QModelIndex,
        role: int = int(Qt.ItemDataRole.DisplayRole),
    ) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        try:
            active_role = ImportPreviewRole(role)
        except (TypeError, ValueError):
            return None
        item = self._items[index.row()]
        values: dict[ImportPreviewRole, object] = {
            ImportPreviewRole.FILE_NAME: item.display_name,
            ImportPreviewRole.TITLE: item.title,
            ImportPreviewRole.ARTIST: item.artist,
            ImportPreviewRole.ALBUM: item.album,
            ImportPreviewRole.DURATION: item.duration_ms,
            ImportPreviewRole.FORMAT: item.format_name,
            ImportPreviewRole.MODE: (
                "引用原文件"
                if item.storage_mode.value == "reference"
                else "复制到播放器"
            ),
            ImportPreviewRole.STATUS: item.status.value,
            ImportPreviewRole.STATUS_LABEL: _STATUS_LABELS[item.status],
            ImportPreviewRole.DUPLICATE: item.status
            in {
                ImportPreviewStatus.LIBRARY_DUPLICATE,
                ImportPreviewStatus.BATCH_DUPLICATE,
            },
            ImportPreviewRole.IMPORTABLE: item.importable,
            ImportPreviewRole.INCLUDED: item.included,
            ImportPreviewRole.REASON: item.reason,
        }
        return values[active_role]

    def get_count(self) -> int:
        return len(self._items)

    count = Property(int, get_count, notify=countChanged, final=True)

    def get_included_importable_count(self) -> int:
        return sum(item.importable and item.included for item in self._items)

    includedImportableCount = Property(
        int,
        get_included_importable_count,
        notify=includedImportableCountChanged,
        final=True,
    )

    @property
    def items(self) -> tuple[ImportPreviewItem, ...]:
        return tuple(self._items)

    def replace_items(self, items: list[ImportPreviewItem]) -> None:
        if any(not isinstance(item, ImportPreviewItem) for item in items):
            raise TypeError("items must contain ImportPreviewItem values")
        old_included = self.get_included_importable_count()
        old_count = len(self._items)
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()
        if old_count != len(self._items):
            self.countChanged.emit()
        if old_included != self.get_included_importable_count():
            self.includedImportableCountChanged.emit()

    def update_item(self, row: int, item: ImportPreviewItem) -> None:
        if not isinstance(item, ImportPreviewItem):
            raise TypeError("item must be ImportPreviewItem")
        if not 0 <= row < len(self._items):
            raise IndexError("preview row is outside the model")
        old_included = self.get_included_importable_count()
        self._items[row] = item
        model_index = self.index(row, 0)
        self.dataChanged.emit(
            model_index,
            model_index,
            [int(role) for role in ImportPreviewRole],
        )
        if old_included != self.get_included_importable_count():
            self.includedImportableCountChanged.emit()

    def clear(self) -> None:
        self.replace_items([])

    @Slot(int, bool, result=bool)
    def setIncluded(self, row: int, included: bool) -> bool:
        if type(row) is not int or type(included) is not bool:
            return False
        if not 0 <= row < len(self._items):
            return False
        item = self._items[row]
        if not item.importable or item.included == included:
            return False
        self.update_item(row, replace(item, included=included))
        return True

    def included_songs(self) -> tuple[object, ...]:
        return tuple(
            item.temporary_song
            for item in self._items
            if item.importable
            and item.included
            and item.temporary_song is not None
        )
