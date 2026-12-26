# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""核价窗口共用的数据模型。行号保留工作表位置，排序和筛选不改写原始行号。"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLineEdit, QStyledItemDelegate

from desktop_style import Choice
from drawing.offers.model import trimmed
from drawing.quote_template import PRINT, RATES
from quote_data import ACTIONS, UNITS
from review_groups import REVIEW

FEES = "安装与补项"
LINES = "明细复核"
GROUPS = "分组取舍"
FILTERS = ("全部明细", "有错误或缺价", "待核", "计入", "排除", "已修改")

# 标题、宽度、对应列。字符串列由联动计算或原始台账生成，禁止直接编辑。
COLUMNS = {
    LINES: (
        ("行", 52, "row"),
        ("编号", 90, "code"),
        ("部件名称", 164, 2),
        ("处理", 82, 12),
        ("单位", 68, 8),
        ("单价", 87, 9),
        ("金额", 97, "amount"),
        ("件数", 60, 6),
        ("长", 71, 3),
        ("宽", 71, 4),
        ("厚", 63, 5),
        ("计费量", 87, "quantity"),
        ("分类 / 行价", 130, "source"),
        ("复核组", 76, "group"),
        ("原备注", 210, 13),
    ),
    RATES: (
        ("构件大类", 177, 0),
        *((unit, 94, c) for c, unit in enumerate(UNITS, 1)),
        ("联动行", 78, "uses"),
    ),
    GROUPS: (
        ("对照号", 86, 1),
        ("组号", 83, 0),
        ("整组处理", 100, 9),
        ("生效", 82, "effective"),
        ("原因", 112, 2),
        ("编号", 99, 3),
        ("图框", 95, 4),
        ("下单日期", 104, 5),
        ("行数", 65, 7),
        ("尺寸与部件", 260, 6),
    ),
    FEES: (
        ("费用名称", 184, 0),
        ("数量", 110, 7),
        ("单位", 78, 8),
        ("单价", 115, 9),
        ("金额", 125, "amount"),
        ("说明", 268, 2),
    ),
}


def _joined(*values):
    return "    ·    ".join(str(v) for v in values if v)


class PriceModel(QAbstractTableModel):
    changed = Signal()
    warning = Signal(str)

    def __init__(self, editor, section, parent):
        super().__init__(parent)
        self.editor = editor
        self.section = section
        self.title = {LINES: PRINT, FEES: PRINT, GROUPS: REVIEW, RATES: RATES}[section]
        self.columns = COLUMNS[section]
        self.visible = []
        self.refresh()

    def _matches(self, r, state, query):
        s = self.editor
        if state == FILTERS[1] and r not in s.calc.errors:
            return False
        if state in ACTIONS and s.calc.states.get(r) != state:
            return False
        if state == FILTERS[5] and not any((PRINT, r, c) in s.edits for c in (2, 3, 4, 5, 6, 8, 9, 12)):
            return False
        if query:
            details = " ".join(
                (
                    str(r + 1),
                    s.data.code(r),
                    s.data.printed.cell(r, 2),
                    s.data.printed.cell(r, 13),
                    self.value(r, "group"),
                    s.evidence(r, 4),
                    s.evidence(r, 16),
                    s.evidence(r, 18),
                )
            )
            if query not in details.casefold():
                return False
        return True

    def refresh(self, state="", query=""):
        s = self.editor
        if self.section == LINES:
            query = query.strip().casefold()
            rows = [r for r in s.data.rows if self._matches(r, state, query)]
        elif self.section == GROUPS:
            rows = list(s.decisions.origins.values())
        else:
            rows = list(s.catalog if self.section == RATES else s.data.fees)
        if rows != self.visible:
            self.beginResetModel()
            self.visible = rows
            self.endResetModel()
        elif rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, len(self.columns) - 1))

    def rowCount(self, parent=None):
        return len(self.visible)

    def columnCount(self, parent=None):
        return len(self.columns)

    def location(self, index):
        return self.visible[index.row()], self.columns[index.column()][2]

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.columns[section][0]
        return None

    def options(self, key):
        if (self.section == LINES and key == 12) or (self.section == GROUPS and key == 9):
            return ACTIONS
        if self.section == LINES and key == 8:
            return UNITS
        return ()

    def value(self, r, key):
        s = self.editor
        sheet = s.sheets[self.title]
        if key == "row":
            return str(r + 1)
        if key == "code":
            return s.data.code(r)
        if key == "uses":
            return str(sum(s.usage[r, u] for u in UNITS))
        if key == "group":
            return s.sheets[REVIEW].cell(s.groups[r], 0) if r in s.groups else ""
        if key == "effective":
            return self.effective(r)
        if key == "source":
            if (r, 9) not in sheet.formulas:
                return "单独行价"
            if r in s.links:
                return s.sheets[RATES].cell(s.links[r], 0)
            return "核对链接"
        if key in ("amount", "quantity"):
            item = s.calc.items.get(r)
            if item:
                return f"{item.amount:,.2f}" if key == "amount" else trimmed(item.quantity)
            return "待修正" if r in s.calc.errors and key == "amount" else ""
        if self.section == LINES:
            if key == 12:
                return s.calc.states.get(r, "待修正")
            if key == 9:
                return s.price(r)
        if self.section == FEES and key == 7 and (r, 7) in sheet.formulas:
            return trimmed(s.calc.area) if not any(pos < s.data.end for pos in s.calc.errors) else "待核算"
        if (r, key) in sheet.formulas:
            return "原表公式"
        return sheet.cell(r, key)

    def effective(self, r):
        choices = self.editor.decisions
        return next((choices.choices[key] for key, row in choices.origins.items() if row == r), "待核")

    def note(self, r, key):
        s = self.editor
        if self.title == RATES:
            if isinstance(key, int) and 1 <= key <= len(UNITS):
                return f"{self.value(r, 0)}   ·   {UNITS[key - 1]}单价关联 {s.usage[r, UNITS[key - 1]]} 行，含待核和排除行。单独行价不受影响。"
            return "选择分类和单位交叉的蓝色格可改价。填写 0 表示免费。"
        if self.title == REVIEW:
            return _joined(self.value(r, 0), self.value(r, 4), self.value(r, 6))
        if self.section == FEES:
            return s.calc.errors.get(r) or _joined(
                self.value(r, 0), self.value(r, 2), "留空单价将不收取这一笔"
            )
        group = self.value(r, "group")
        return _joined(
            s.calc.errors.get(r),
            f"第 {r + 1} 行",
            s.data.code(r),
            self.value(r, 2),
            f"{group} 在分组取舍中处理" if group else "",
            self.value(r, 13),
            s.evidence(r, 18),
        )

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        r, key = self.location(index)
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if isinstance(key, int) and self.editor.editable(self.title, r, key):
            flags |= Qt.ItemIsEditable
        return flags

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r, key = self.location(index)
        if role in (Qt.DisplayRole, Qt.EditRole):
            text = self.value(r, key)
            if role == Qt.EditRole:
                return "" if text == "待修正" else text
            if not text and self.section == LINES and key == 9 and self.editor.calc.states.get(r) == "计入":
                return "缺价"
            if self.section == RATES and isinstance(key, int) and 1 <= key <= len(UNITS) and not text:
                return "待填" if self.editor.usage[r, UNITS[key - 1]] else "—"
            if self.section == FEES and key == 9 and not text:
                return "不收取"
            if self.section == LINES and key == 12 and r in self.editor.groups:
                return text + " · 组"
            return text.replace("\n", "  ")
        if role == Qt.ToolTipRole:
            return self.note(r, key)
        if role == Qt.TextAlignmentRole:
            if (
                key in ("code", "source")
                or self.section in (FEES, LINES)
                and key in (0, 2, 13)
                or self.title == RATES
                and key == 0
            ):
                return int(Qt.AlignLeft | Qt.AlignVCenter)
            return int(Qt.AlignCenter)
        if role in (Qt.ForegroundRole, Qt.BackgroundRole):
            if role == Qt.BackgroundRole:
                if (self.title, r, key) in self.editor.edits:
                    return QColor("#D8F4E8")
                if self.title == PRINT and r in self.editor.calc.errors and key in ("amount", "row"):
                    return QColor("#FFF0E3")
                if self.flags(index) & Qt.ItemIsEditable:
                    return QColor("#F1F7FE")
            elif (
                self.section == RATES
                and isinstance(key, int)
                and 1 <= key <= len(UNITS)
                and not self.value(r, key)
            ):
                return QColor("#9E5F15") if self.editor.usage[r, UNITS[key - 1]] else QColor("#ABB9B9")
            elif self.title == PRINT and key == 9 and self.section == FEES and not self.value(r, key):
                return QColor("#789490")
            elif key == "amount" and r in self.editor.calc.errors:
                return QColor("#AF4D20")
            elif self.options(key) == ACTIONS or key == "effective":
                return QColor({"计入": "#007761", "待核": "#A15113"}.get(self.value(r, key), "#69797B"))
            elif self.flags(index) & Qt.ItemIsEditable:
                return QColor("#1A6098")
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not index.isValid():
            return False
        r, key = self.location(index)
        if str(value) == self.data(index, Qt.EditRole):
            return True
        try:
            changed = self.editor.change(self.title, r, key, value)
        except ValueError as exc:
            self.warning.emit(str(exc))
            return False
        if changed:
            self.changed.emit()
        return True


class PriceDelegate(QStyledItemDelegate):
    """选择项使用下拉框，数值和名称统一由业务层校验。"""

    def createEditor(self, parent, option, index):
        model = index.model()
        options = model.options(model.location(index)[1])
        if options:
            control = Choice()
            control.setParent(parent)
            control.addItems(options)

            def apply():
                self.commitData.emit(control)
                self.closeEditor.emit(control)

            control.activated.connect(apply)
            control.setStyleSheet("QComboBox{padding:0 14px 0 4px; min-height:22px;}")
            return control
        control = QLineEdit(parent)
        control.setAcceptDrops(False)
        control.setMaxLength(120)
        control.setStyleSheet("QLineEdit{padding:0 4px; min-height:22px;}")
        return control

    def setEditorData(self, control, index):
        value = index.data(Qt.EditRole)
        if isinstance(control, Choice):
            control.setCurrentIndex(control.findText(value))
        else:
            control.setText(value)
            control.selectAll()

    def setModelData(self, control, model, index):
        if isinstance(control, Choice) and control.currentIndex() < 0:
            return
        value = control.currentText() if isinstance(control, Choice) else control.text()
        model.setData(index, value, Qt.EditRole)
