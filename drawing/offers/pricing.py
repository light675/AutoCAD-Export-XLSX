# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可撤销的内表核价。只允许编辑明确的输入格，组联动和计算结果保持为模板公式。"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from drawing.naming.types import checked_name, needs_name
from drawing.quote_template import LEDGER, PRINT, RATES
from quote_data import ACTIONS, UNITS
from review_groups import REVIEW

from .contract import Decisions, constant, expression, linked_rate_row, unit_price
from .model import trimmed
from .reader import Form, as_snapshot, calculate, read_form


@dataclass(frozen=True)
class Cell:
    """保留单元格类型以区分真正的数字和数字文本，也用于恢复原本的联动引用。"""

    text: str
    number: bool = False
    formula: bool = False

    @classmethod
    def read(cls, sheet, r, c):
        return cls(sheet.cell(r, c), (r, c) in sheet.numbers, (r, c) in sheet.formulas)

    def write(self, sheet, r, c):
        row = sheet.rows[r]
        row.extend([""] * max(0, c + 1 - len(row)))
        row[c] = self.text
        for positions, enabled in ((sheet.numbers, self.number), (sheet.formulas, self.formula)):
            if enabled:
                positions.add((r, c))
            else:
                positions.discard((r, c))


def numeric(text, *, positive=False, whole=False):
    if not text:
        return Cell("")
    text = unicodedata.normalize("NFKC", text)
    if not re.fullmatch(r"(?:[0-9]{1,11}(?:\.[0-9]{0,6})?|\.[0-9]{1,6})", text):
        raise ValueError("请输入非负数，最多 11 位整数、6 位小数，不含单位或千位分隔符。")
    value = Decimal(text)
    if (positive and not value) or (whole and value != int(value)):
        raise ValueError("件数必须为正整数。" if whole else "尺寸必须大于零。")
    if len(value.normalize().as_tuple().digits) > 15:
        raise ValueError("数值超出 Excel 的 15 位有效数字，请减少小数位。")
    return Cell(trimmed(value), number=True)


def ledger_links(data):
    result = {}
    sheet = data.sheets.get(LEDGER)
    if sheet and sheet.cell(3, 0) == "报价行" and sheet.cell(3, 5) == "部件名称":
        for index in range(4, len(sheet.rows)):
            value = sheet.cell(index, 0)
            if (index, 0) in sheet.formulas or not re.fullmatch(r"[0-9]{1,7}", value):
                continue
            row = int(value) - 1
            if row in data.rows:
                result[row] = index if row not in result else None
    return {r: i for r, i in result.items() if i is not None}


class Pricing:
    """行列参数为零基。用一次事务联动台账或清除已过期的行价，任何一步出错都可以撤销。"""

    def __init__(self, data: Form):
        self.data = data
        self.sheets = data.sheets
        self.origin = {}
        self.edits = {}
        self.history = []
        self.future = []
        self.ledger = ledger_links(data)
        self.links = {}
        self.groups = {}
        self.catalog = self._catalog()
        self.decisions = Decisions(self.sheets.get(REVIEW))
        for r in data.rows:
            if (r, 9) in data.printed.formulas:
                try:
                    self.links[r] = linked_rate_row(data.printed, r, self.sheets.get(RATES))
                except ValueError:
                    # 遇到自定义公式保留原值并禁止直接编辑。
                    pass
            if (r, 12) in data.printed.formulas:
                group = self.decisions.origins.get(expression(data.printed, r, 12))
                if group is not None:
                    self.groups[r] = group
        self._recalculate()

    @classmethod
    def open(cls, path: Path):
        return cls(read_form(path, with_ledger=True))

    def _catalog(self):
        rates = self.sheets.get(RATES)
        if not rates or tuple(rates.cell(3, i) for i in range(1, 8)) != UNITS:
            return []
        return [r for r in range(4, len(rates.rows)) if rates.cell(r, 0)]

    def _recalculate(self):
        self.decisions = Decisions(self.sheets.get(REVIEW))
        self.calc = calculate(self.data, self.decisions)
        self.usage = Counter()
        for r in self.data.rows:
            if (r, 9) in self.data.printed.formulas and r in self.links:
                self.usage[self.links[r], self.data.printed.cell(r, 8)] += 1

    def preview(self):
        return as_snapshot(self.data, self.calc)

    def read(self, title, r, c):
        return Cell.read(self.sheets[title], r, c)

    def evidence(self, r, column):
        if r not in self.ledger:
            return ""
        return self.sheets[LEDGER].cell(self.ledger[r], column)

    def price(self, r):
        try:
            unit = self.data.printed.cell(r, 8)
            if unit not in UNITS:
                return ""
            return trimmed(unit_price(self.data.printed, r, unit, self.sheets.get(RATES), optional=True))
        except ValueError:
            return "待修正"

    def editable(self, title, r, c):
        if title not in self.sheets:
            return False
        sheet = self.sheets[title]
        if title == PRINT and r in self.data.rows and c == 9:
            return (r, 9) not in sheet.formulas or r in self.links
        if (r, c) in sheet.formulas:
            return False
        if title == PRINT and r in self.data.rows:
            if c == 2:
                if LEDGER not in self.sheets:
                    return True
                if r not in self.ledger or (self.ledger[r], 5) in self.sheets[LEDGER].formulas:
                    return False
                before, after = sheet.cell(r, 2), self.evidence(r, 5)
                return before == after or (needs_name(before) and needs_name(after))
            return c in (3, 4, 5, 6, 8, 12)
        if title == PRINT and r in self.data.fees:
            return c in (0, 7, 9)
        if title == RATES:
            return r in self.catalog and 1 <= c <= len(UNITS)
        if title == REVIEW:
            return r in self.decisions.origins.values() and c == 9
        return False

    def _group_value(self, r, text):
        sheet = self.sheets[REVIEW]
        compare = constant(sheet, r, 1)
        if text == "计入":
            for other in self.decisions.origins.values():
                if other != r and sheet.cell(other, 1) == compare and sheet.cell(other, 9) == "计入":
                    raise ValueError(
                        f"对照号 {compare} 已选择 {sheet.cell(other, 0)}。请先将原版本改为待核或排除。"
                    )
        return Cell(text)

    def _convert(self, key, text):
        title, r, c = key
        if not self.editable(*key):
            raise ValueError("这里是联动、受限或只读字段，请在对应的复核页修改。")
        text = str(text).strip()
        if title == REVIEW or c == 12:
            if text not in ACTIONS:
                raise ValueError("处理方式应为计入、待核或排除。")
            return self._group_value(r, text) if title == REVIEW else Cell(text)
        if title == PRINT:
            if c == 8:
                if text not in UNITS:
                    raise ValueError("请选择有效的计价单位。")
                return Cell(text)
            if c in (0, 2):
                return Cell(checked_name(text))
            if c in (3, 4, 5, 6):
                return numeric(text, positive=True, whole=c == 6)
            if c == 9 and not text and r in self.links:
                return self.origin.get(key, self.read(*key))
        return numeric(text)

    def change(self, title, r, c, value):
        key = (title, r, c)
        new = self._convert(key, value)
        changes = {key: new}
        if title == PRINT and r in self.data.rows:
            if c == 2 and r in self.ledger:
                changes[LEDGER, self.ledger[r], 5] = new
            if c == 8 and new.text != self.data.printed.cell(r, 8):
                if not self.editable(PRINT, r, 9):
                    raise ValueError("此行使用自定义单价，不能在软件内更换单位。")
                if (r, 9) not in self.data.printed.formulas:
                    # 单位变化后，旧的手填单价不再适用。
                    changes[PRINT, r, 9] = self._convert((PRINT, r, 9), "")
        return self._commit(changes)

    def fill_missing(self, unit, value):
        """只补分类页空白且明细实际引用的价格，不覆盖已有 0 元或任何行价。"""
        if unit not in UNITS or not str(value).strip():
            raise ValueError("请选择计价单位并填写单价。")
        c = UNITS.index(unit) + 1
        amount = numeric(str(value).strip())
        edits = {
            (RATES, r, c): amount
            for r in self.catalog
            if self.usage[r, unit] and self.editable(RATES, r, c) and not self.read(RATES, r, c).text
        }
        return self._commit(edits)

    def _commit(self, changes):
        before = {key: self.read(*key) for key in changes if self.read(*key) != changes[key]}
        if not before:
            return 0
        after = {key: changes[key] for key in before}
        self._apply(after)
        self.history.append((before, after))
        self.future.clear()
        return len(after)

    def _apply(self, changes):
        for key, cell in changes.items():
            title, r, c = key
            original = self.origin.setdefault(key, self.read(*key))
            cell.write(self.sheets[title], r, c)
            if cell == original:
                self.edits.pop(key, None)
            else:
                self.edits[key] = cell
        self._recalculate()

    def undo(self):
        if self.history:
            pair = self.history.pop()
            self._apply(pair[0])
            self.future.append(pair)

    def redo(self):
        if self.future:
            pair = self.future.pop()
            self._apply(pair[1])
            self.history.append(pair)
