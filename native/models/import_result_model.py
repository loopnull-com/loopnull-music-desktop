from __future__ import annotations

from enum import IntEnum
from typing import Final

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    Property,
    Signal,
    Qt,
)

from native.domain.user_import_workflow import (
    ImportResultCategory,
    ImportResultEntry,
)


class ImportResultRole(IntEnum):
    FILE_NAME = int(Qt.ItemDataRole.UserRole) + 1
    CATEGORY = FILE_NAME + 1
    CATEGORY_LABEL = CATEGORY + 1
    MESSAGE = CATEGORY_LABEL + 1
    SUCCESS = MESSAGE + 1
    DUPLICATE = SUCCESS + 1
    FAILURE = DUPLICATE + 1


_ROLE_NAMES: Final = {
    ImportResultRole.FILE_NAME: b"fileName",
    ImportResultRole.CATEGORY: b"category",
    ImportResultRole.CATEGORY_LABEL: b"categoryLabel",
    ImportResultRole.MESSAGE: b"message",
    ImportResultRole.SUCCESS: b"success",
    ImportResultRole.DUPLICATE: b"duplicate",
    ImportResultRole.FAILURE: b"failure",
}

_CATEGORY_LABELS: Final = {
    ImportResultCategory.IMPORTED: "成功导入",
    ImportResultCategory.EXISTING: "已存在",
    ImportResultCategory.BATCH_DUPLICATE: "同批重复",
    ImportResultCategory.USER_EXCLUDED: "用户排除",
    ImportResultCategory.UNSUPPORTED_FORMAT: "格式不支持",
    ImportResultCategory.READ_FAILED: "读取失败",
    ImportResultCategory.COPY_FAILED: "复制失败",
    ImportResultCategory.DATABASE_FAILED: "数据库失败",
    ImportResultCategory.CANCELLED: "用户取消",
    ImportResultCategory.CHECK_FAILED: "检查失败",
}

_DUPLICATE_CATEGORIES: Final = {
    ImportResultCategory.EXISTING,
    ImportResultCategory.BATCH_DUPLICATE,
}
_SKIPPED_CATEGORIES: Final = {
    ImportResultCategory.USER_EXCLUDED,
    ImportResultCategory.UNSUPPORTED_FORMAT,
}
_FAILURE_CATEGORIES: Final = {
    ImportResultCategory.READ_FAILED,
    ImportResultCategory.COPY_FAILED,
    ImportResultCategory.DATABASE_FAILED,
    ImportResultCategory.CHECK_FAILED,
}


class ImportResultModel(QAbstractListModel):
    summaryChanged = Signal()

    def __init__(self, *, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._items: list[ImportResultEntry] = []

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
            active_role = ImportResultRole(role)
        except (TypeError, ValueError):
            return None
        item = self._items[index.row()]
        values: dict[ImportResultRole, object] = {
            ImportResultRole.FILE_NAME: item.display_name,
            ImportResultRole.CATEGORY: item.category.value,
            ImportResultRole.CATEGORY_LABEL: _CATEGORY_LABELS[item.category],
            ImportResultRole.MESSAGE: item.message,
            ImportResultRole.SUCCESS: (
                item.category is ImportResultCategory.IMPORTED
            ),
            ImportResultRole.DUPLICATE: item.category
            in _DUPLICATE_CATEGORIES,
            ImportResultRole.FAILURE: item.category in _FAILURE_CATEGORIES,
        }
        return values[active_role]

    @property
    def items(self) -> tuple[ImportResultEntry, ...]:
        return tuple(self._items)

    def replace_items(self, items: list[ImportResultEntry]) -> None:
        if any(not isinstance(item, ImportResultEntry) for item in items):
            raise TypeError("items must contain ImportResultEntry values")
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()
        self.summaryChanged.emit()

    def clear(self) -> None:
        self.replace_items([])

    def _count(self, categories: set[ImportResultCategory]) -> int:
        return sum(item.category in categories for item in self._items)

    def get_total_count(self) -> int:
        return len(self._items)

    totalCount = Property(int, get_total_count, notify=summaryChanged, final=True)

    def get_success_count(self) -> int:
        return self._count({ImportResultCategory.IMPORTED})

    successCount = Property(int, get_success_count, notify=summaryChanged, final=True)

    def get_duplicate_count(self) -> int:
        return self._count(_DUPLICATE_CATEGORIES)

    duplicateCount = Property(
        int,
        get_duplicate_count,
        notify=summaryChanged,
        final=True,
    )

    def get_skipped_count(self) -> int:
        return self._count(_SKIPPED_CATEGORIES)

    skippedCount = Property(int, get_skipped_count, notify=summaryChanged, final=True)

    def get_failed_count(self) -> int:
        return self._count(_FAILURE_CATEGORIES)

    failedCount = Property(int, get_failed_count, notify=summaryChanged, final=True)

    def get_cancelled_count(self) -> int:
        return self._count({ImportResultCategory.CANCELLED})

    cancelledCount = Property(
        int,
        get_cancelled_count,
        notify=summaryChanged,
        final=True,
    )
