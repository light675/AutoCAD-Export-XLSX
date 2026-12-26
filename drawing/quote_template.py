# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""软件生成的报价表契约。精确识别联动模板，任何自定义公式都不求值。"""

from __future__ import annotations

from drawing.tabular import Sheet
from quote_data import UNITS, number, prefix_label

PRINT = "报价表（打印版）"
LEDGER = "明细台账（可筛选）"
RATES = "分类单价"


def rate_formula(row, rate_row):
    # 不直接引用空价格格，避免在表格引擎中产生虚假的零元报价。
    units = f"'{RATES}'!$B$4:$H$4"
    prices = f"'{RATES}'!$B${rate_row}:$H${rate_row}"
    lookup = f"INDEX({prices},1,MATCH(I{row},{units},0))"
    return f'=IF(COUNTIF({units},I{row})<>1,"",IF({lookup}="","",{lookup}))'


class RateLinks:
    """联动价只取分类页指定的、可核对的常量。与公式缓存无关。"""

    def __init__(self, table: Sheet | None):
        self.table = table
        self.rows = {}
        if not table or tuple(table.cell(3, i) for i in range(1, 8)) != UNITS:
            return
        for r in range(4, len(table.rows)):
            title = table.cell(r, 0)
            if title:
                self.rows[title] = r if title not in self.rows else None

    def restore(self, printed: Sheet, r: int, entry: dict):
        category = prefix_label(entry.get("部件编号", ""))
        row = self.rows.get(category)
        unit = entry.get("单位")
        if row is None or unit not in UNITS:
            return False
        if (r, 9) not in printed.formulas or printed.cell(r, 9) != rate_formula(r + 1, row + 1):
            return False
        c = UNITS.index(unit) + 1
        if (row, c) in self.table.formulas or (r, 8) in printed.formulas:
            return False
        value = self.table.cell(row, c).strip()
        if value:
            price = number(value)
            if price is None or price < 0:
                return False
            entry["_category_rate"] = price
        return True


def imported_rates(lines):
    """只恢复由已验证模板直接引用的分类单价，手填行价始终优先。"""
    return {
        (line.category, line.unit): line.source["_category_rate"]
        for line in lines
        if "_category_rate" in line.source
    }


def line_price(line, prices):
    if line.price is not None or line.source.get("单价"):
        return line.price
    return line.source.get("_category_rate", prices.get(line.unit))
