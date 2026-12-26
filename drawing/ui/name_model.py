# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""补名审核表的数据模型。建议、采纳状态和人工编辑相互独立，筛选不会丢失选择。"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, Qt, Signal
from PySide6.QtGui import QColor

from drawing.naming.suggest import Plan, context_text
from drawing.naming.types import Item, Suggestion, checked_name

COLUMNS = (
    "采纳",
    "原表行",
    "建议名称 · 可改",
    "依据",
    "分值",
    "编号",
    "尺寸 / mm",
    "数量",
    "工作表",
    "原文或备注",
)
FILTERS = ("待补全部", "强证据", "有建议", "多种可能", "无建议", "AI 建议", "已采纳")


class NameModel(QAbstractTableModel):
    counts_changed = Signal()
    warning = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.plan: Plan | None = None
        self.items: list[Item] = []
        self.visible: list[Item] = []
        self.accepted: set[str] = set()
        self.manual = {}
        self.ai: dict[str, Suggestion] = {}
        self.by_id = {}
        self.filter_index = 0
        self.query = ""

    def use(self, plan):
        self.plan = plan
        self.items = plan.sorted_items() if plan else []
        self.by_id = {row.key: row for row in self.items}
        self.accepted.clear()
        self.manual.clear()
        self.ai.clear()
        self.apply_filter(0, "")

    def recommendation(self, row):
        if row.key in self.manual:
            return Suggestion(row.key, self.manual[row.key], 1.0, "人工填写", "经人工修改。")
        if row.key in self.ai:
            return self.ai[row.key]
        return self.plan.suggestions.get(row.key)

    def apply_ai(self, suggestions):
        for key, proposal in suggestions.items():
            if key in self.by_id and key not in self.manual and key not in self.accepted:
                self.ai[key] = proposal
        self.apply_filter(self.filter_index, self.query)

    def apply_filter(self, index, query):
        self.filter_index = index
        self.query = query.casefold().strip()
        self.beginResetModel()
        self.visible = []
        for row in self.items:
            p = self.recommendation(row)
            if index == 1 and not (p and p.reliable):
                continue
            if index == 2 and not p:
                continue
            if index == 3 and row.key not in self.plan.alternatives:
                continue
            if index == 4 and p:
                continue
            if index == 5 and row.key not in self.ai:
                continue
            if index == 6 and row.key not in self.accepted:
                continue
            if self.query:
                text = " ".join(
                    [row.sheet, str(row.row), row.code, row.size_text, context_text(row), p.name if p else ""]
                )
                if self.query not in text.casefold():
                    continue
            self.visible.append(row)
        self.endResetModel()
        self.counts_changed.emit()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.visible)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(COLUMNS)

    def headerData(self, i, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return COLUMNS[i] if orientation == Qt.Horizontal else str(i + 1)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.visible):
            return None
        row = self.visible[index.row()]
        c = index.column()
        p = self.recommendation(row)
        if role == Qt.CheckStateRole and c == 0 and p:
            return Qt.Checked if row.key in self.accepted else Qt.Unchecked
        if role == Qt.TextAlignmentRole and c in (1, 4, 7):
            return int(Qt.AlignCenter)
        if role == Qt.BackgroundRole and c == 2:
            return QColor("#E7F6F0" if row.key in self.accepted else "#F0F6FA" if p else "#FFF4DA")
        if role == Qt.ForegroundRole and c in (3, 4):
            return QColor("#097860" if p and p.reliable else "#8D550A")
        if role not in (Qt.DisplayRole, Qt.ToolTipRole, Qt.EditRole):
            return None
        if c == 2 and role == Qt.EditRole:
            return p.name if p else ""
        if role == Qt.ToolTipRole and c in (2, 3, 4):
            return self.description(row)
        status = "有歧义" if row.key in self.plan.alternatives else "证据不足"
        return (
            "",
            str(row.row),
            p.name if p else "双击填写",
            p.method if p else status,
            f"{p.confidence:.0%}" if p and p.method != "人工填写" and p.confidence else "—",
            row.code,
            row.size_text,
            f"{row.quantity:g}" if row.quantity else "",
            row.sheet,
            context_text(row),
        )[c]

    def flags(self, index):
        flags = super().flags(index)
        if not index.isValid():
            return flags
        if index.column() == 0 and self.recommendation(self.visible[index.row()]):
            return flags | Qt.ItemIsUserCheckable
        if index.column() == 2:
            return flags | Qt.ItemIsEditable
        return flags

    def setData(self, index, value, role=Qt.EditRole):
        if not index.isValid():
            return False
        row = self.visible[index.row()]
        if role == Qt.CheckStateRole and index.column() == 0 and self.recommendation(row):
            if value in (Qt.Checked, Qt.Checked.value):
                self.accepted.add(row.key)
            else:
                self.accepted.discard(row.key)
        elif role == Qt.EditRole and index.column() == 2:
            try:
                name = checked_name(value)
            except ValueError as exc:
                self.warning.emit(str(exc))
                return False
            self.manual[row.key] = name
            self.accepted.add(row.key)
        else:
            return False
        self.dataChanged.emit(self.index(index.row(), 0), self.index(index.row(), 4))
        self.counts_changed.emit()
        return True

    def approve_reliable(self):
        self.accepted.update(
            row.key for row in self.visible if (p := self.recommendation(row)) and p.reliable
        )
        self.refresh()

    def uncheck(self):
        self.accepted.clear()
        self.refresh()

    def refresh(self):
        if self.filter_index == 6:
            self.apply_filter(self.filter_index, self.query)
            return
        if self.visible:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.visible) - 1, 4))
        self.counts_changed.emit()

    def changes(self):
        return {key: self.recommendation(self.by_id[key]).name for key in self.accepted}

    def description(self, row):
        p = self.recommendation(row)
        local = self.plan.suggestions.get(row.key)
        parts = [f"{row.sheet}  ·  第 {row.row} 行    {row.size_text} mm"]
        if p:
            parts.append(p.method + "    " + p.reason)
        if local and p != local:
            parts.append(f"本地原建议    {local.name}（{local.method}）")
        if options := self.plan.alternatives.get(row.key):
            parts.append("可能的名称    " + "、".join(options))
        if row.linked:
            parts.append("同时补入    " + "、".join(f"{name} 第 {n} 行" for name, n, _ in row.linked))
        parts.append("原始依据    " + (context_text(row) or "该行未记录原文或备注。"))
        return "\n".join(parts)
