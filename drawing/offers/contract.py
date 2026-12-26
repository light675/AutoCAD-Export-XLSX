# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""仅还原本程序生成的明确公式。拒绝外部链接、手写运算和计算结果缓存。"""

from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal, InvalidOperation

from openpyxl.utils import get_column_letter

from csv_to_quote_xlsx import DATA_START, area_formula, extras_formula, grand_formula, group_amount
from drawing.quote_template import RATES, rate_formula
from drawing.tabular import Sheet
from quote_data import ACTIONS, UNITS
from review_groups import REVIEW, group_choice, review_formula


def address(sheet, r, c):
    return f"「{sheet.title}」{get_column_letter(c + 1)}{r + 1}"


def constant(sheet, r, c):
    if (r, c) in sheet.formulas:
        raise ValueError(f"{address(sheet, r, c)} 请改填确定的数值或文字。")
    return sheet.cell(r, c).strip()


def amount(sheet, r, c, *, positive=False, optional=False):
    text = constant(sheet, r, c)
    if optional and not text:
        return None
    if not text:
        raise ValueError(f"{address(sheet, r, c)} 未填写。")
    try:
        value = Decimal(text)
        if (r, c) not in sheet.numbers or not value.is_finite() or value < 0 or (positive and not value):
            raise InvalidOperation
    except InvalidOperation as exc:
        required = "正数" if positive else "非负数"
        raise ValueError(f"{address(sheet, r, c)} 需要{required}，请勿将数字存为文本。") from exc
    if value >= 10**11 or value.as_tuple().exponent < -6:
        raise ValueError(f"{address(sheet, r, c)} 请核对数量级，小数位不能超过六位。")
    return value


def expression(sheet, r, c):
    # 部分表格软件保存时会省略中文工作表名称两侧的单引号。
    if (r, c) not in sheet.formulas:
        return ""
    text = sheet.cell(r, c)
    for name in (RATES, REVIEW):
        text = text.replace(name + "!", f"'{name}'!")
    return text


def require_formula(sheet, r, c, expected):
    if expression(sheet, r, c) != expected:
        raise ValueError(f"{address(sheet, r, c)} 与标准报价公式不符，请恢复原公式或重新导出。")


def verify_print(sheet: Sheet):
    expected = {0: "序号", 1: "部件编号", 2: "部件名称", 6: "件数", 7: "计费量", 8: "单位", 12: "处理"}
    if any(constant(sheet, 7, k) != v for k, v in expected.items()):
        raise ValueError("报价页的列位置已更改，请使用本软件生成的完整报价工作簿。")
    subtotal = [i for i in range(DATA_START, len(sheet.rows)) if sheet.cell(i, 0) == "产品小计"]
    if len(subtotal) != 1:
        raise ValueError("无法识别产品小计，请保留报价表的合计区。")
    end = subtotal[0]
    if sheet.cell(end + 6, 0) != "本次报价合计（人民币元）":
        raise ValueError("合计行已移动，请保留报价表的费用和合计区。")
    require_formula(sheet, 1, 8, f"=K{end + 7}")
    require_formula(sheet, end, 7, area_formula(end))
    require_formula(sheet, end, 10, group_amount(DATA_START, end))
    require_formula(sheet, end + 5, 10, extras_formula(end + 2, end + 5))
    require_formula(sheet, end + 6, 10, grand_formula(end))
    return end


class Decisions:
    """重现报价页 M 列的整组复核。重复组号或选择了多个冲突版本时，保持待核。"""

    def __init__(self, table: Sheet | None):
        self.choices = {}
        self.origins = {}
        if table is None:
            return
        end = max((r + 1 for r in range(4, len(table.rows)) if table.cell(r, 0)), default=4)
        rows = []
        for r in range(4, end):
            key = constant(table, r, 0)
            compare = constant(table, r, 1)
            action = constant(table, r, 9)
            require_formula(table, r, 10, group_choice(r + 1, end))
            if not re.fullmatch(r"R\d{3,7}", key) or not re.fullmatch(r"P\d{3,7}", compare):
                raise ValueError(f"分组复核第 {r + 1} 行组号被更改，请检查原表。")
            rows.append((key, compare, action))
        counts = Counter(t for t, _, _ in rows)
        included = Counter(c for _, c, action in rows if action == "计入")
        for r, (key, compare, action) in enumerate(rows, 4):
            if counts[key] != 1 or action not in ACTIONS or (action == "计入" and included[compare] != 1):
                action = "待核"
            formula = review_formula(key, end)
            self.choices[formula] = action
            if counts[key] == 1:
                self.origins[formula] = r

    def resolve(self, sheet, r):
        value = sheet.cell(r, 12)
        if (r, 12) in sheet.formulas:
            value = self.choices.get(expression(sheet, r, 12))
        if value not in ACTIONS:
            raise ValueError(f"报价页 M{r + 1} 处理状态无效，请选择计入、排除或待核。")
        return value


def linked_rate_row(sheet, r, rates):
    """仅解析本模板内能精确核对的 J 列引用。返回零基行。"""
    if (r, 9) not in sheet.formulas:
        return None
    formula = expression(sheet, r, 9)
    pos = re.search(r"INDEX\('分类单价'!\$B\$(\d{1,7}):\$H\$", formula)
    target = int(pos[1]) if pos else 0
    if rates is None or not 5 <= target <= len(rates.rows) or formula != rate_formula(r + 1, target):
        raise ValueError(f"报价页 J{r + 1} 单价链接无法核对，可改填数字单价。")
    if tuple(constant(rates, 3, i) for i in range(1, 8)) != UNITS:
        raise ValueError("分类单价表的单位已变动，请恢复表头或直接填写报价页单价。")
    return target - 1


def unit_price(sheet, r, unit, rates, *, optional=False):
    target = linked_rate_row(sheet, r, rates)
    if target is None:
        return amount(sheet, r, 9, optional=optional)
    column = UNITS.index(unit) + 1
    try:
        return amount(rates, target, column, optional=optional)
    except ValueError as exc:
        raise ValueError(f"报价页第 {r + 1} 行，{exc}") from exc
