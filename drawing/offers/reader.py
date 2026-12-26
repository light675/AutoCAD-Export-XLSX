# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从内部报价页重建只含已计入行的独立客户单，不复制任何工作表、批注或原文件属性。"""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from csv_to_quote_xlsx import DATA_START, fee_amount, row_amount, row_quantity
from drawing.billing import line_amount, units_for
from drawing.quote_template import LEDGER, PRINT, RATES
from drawing.tabular import MAX_BYTES, Sheet, xlsx_sheets
from drawing.xlsx_xml import protections
from quote_data import UNITS
from review_groups import REVIEW

from .contract import Decisions, amount, constant, require_formula, unit_price, verify_print
from .model import Identity, Item, Offer, Snapshot, trimmed


def fingerprint(path):
    if not path.is_file() or path.suffix.lower() != ".xlsx" or path.stat().st_size > MAX_BYTES:
        raise ValueError("请选择本软件生成且不超过 100 MB 的完整 XLSX 报价表。")
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def verify_snapshot(snapshot: Snapshot | Form):
    if fingerprint(snapshot.path) != snapshot.digest:
        raise ValueError("报价工作簿在预览后发生变化，请重新读取并核对。")


def _merged_codes(path, sheet, end):
    result = {}
    merged = protections(path, [PRINT])[PRINT].areas
    for c, a, right, b in merged:
        if c == right == 2 and DATA_START <= a <= b <= end:
            code = constant(sheet, a - 1, 1)
            for r in range(a, b):
                if r in result or sheet.cell(r, 1):
                    raise ValueError(f"报价页 B{r + 1} 有重叠的合并编号。")
                result[r] = code
    return result


def _name(sheet, r, c):
    name = constant(sheet, r, c)
    if not name or name == "待补名称" or "…见台账" in name or len(name) > 120:
        raise ValueError(f"报价页第 {r + 1} 行请补充完整、适合交付的名称。")
    return " ".join(name.split())


def _product(sheet, r, code, rates):
    require_formula(sheet, r, 7, row_quantity(r + 1))
    name = _name(sheet, r, 2)
    unit = constant(sheet, r, 8)
    if unit not in UNITS:
        raise ValueError(f"报价页 I{r + 1} 请使用模板内的计价单位。")
    pieces = amount(sheet, r, 6, positive=True)
    if pieces != int(pieces):
        raise ValueError(f"报价页 G{r + 1} 件数需要正整数。")
    # 只有实际填写的尺寸出现在客户单。按面积和按米报价必须具备相应维度。
    dims = tuple(amount(sheet, r, c, positive=True, optional=True) for c in (3, 4, 5))
    if (unit == "平方" and not all(dims[:2])) or (unit == "米" and not dims[0]):
        raise ValueError(f"报价页第 {r + 1} 行计价尺寸不完整。")
    size = " × ".join(trimmed(d) or "—" for d in dims) if any(dims) else ""
    if len(code) > 90 or "…见台账" in code:
        raise ValueError(f"报价页 B{r + 1} 请填写简短完整的部件编号。")
    units = units_for(pieces, unit, dims)
    if units < Decimal(".000001") or units >= 10**12:
        raise ValueError(f"报价页第 {r + 1} 行计费量过大或过小，请核对单位。")
    price = unit_price(sheet, r, unit, rates)
    return Item(
        " ".join(code.split()), name, size, int(pieces), unit, units, price, line_amount(price, units)
    )


def _extra_item(sheet, r, end, area):
    require_formula(sheet, r, 10, fee_amount(r + 1))
    rate = amount(sheet, r, 9, optional=True)
    if rate is None:
        return None
    if r == end + 1 and (r, 7) in sheet.formulas:
        require_formula(sheet, r, 7, f"=H{end + 1}")
        quantity = area
    else:
        quantity = amount(sheet, r, 7)
    name = _name(sheet, r, 0)
    unit = constant(sheet, r, 8)
    if not unit or len(unit) > 6:
        raise ValueError(f"报价页 I{r + 1} 请核对费用单位。")
    return Item("", name, "", None, unit, quantity, rate, line_amount(rate, quantity), fee=True)


@dataclass
class Form:
    """内部报价的工作数据。与对外 Offer 分开，避免带出原图信息。所有下标均从 0 开始。"""

    path: Path
    digest: str
    sheets: dict[str, Sheet]
    end: int
    merged: dict[int, str]

    @property
    def rows(self):
        return range(DATA_START - 1, self.end)

    @property
    def fees(self):
        return range(self.end + 1, self.end + 5)

    @property
    def printed(self):
        return self.sheets[PRINT]

    def code(self, r):
        return self.merged.get(r) or constant(self.printed, r, 1)


def read_form(path: Path, *, with_ledger=False) -> Form:
    path = Path(path).absolute()
    digest = fingerprint(path)
    titles = {PRINT, RATES, REVIEW}
    if with_ledger:
        titles.add(LEDGER)
    source = xlsx_sheets(path, titles=titles, track_numbers=True)
    sheets = {s.title: s for s in source if not s.hidden}
    if PRINT not in sheets:
        raise ValueError("需要带有「报价表（打印版）」的完整工作簿。请先在工作台导出。")
    sheet = sheets[PRINT]
    end = verify_print(sheet)
    data = Form(path, digest, sheets, end, _merged_codes(path, sheet, end))
    verify_snapshot(data)
    return data


@dataclass
class Calculation:
    """与 Excel 的处理状态和单价公式相同。缺价时只提供已核准部分的统计。"""

    states: dict[int, str] = field(default_factory=dict)
    items: dict[int, Item] = field(default_factory=dict)
    errors: dict[int, str] = field(default_factory=dict)
    area: Decimal = Decimal(0)

    @property
    def counts(self):
        return Counter(self.states.values())

    @property
    def total(self):
        return sum((item.amount for item in self.items.values()), Decimal("0.00"))


def calculate(data: Form, decisions=None) -> Calculation:
    sheet = data.printed
    decisions = decisions or Decisions(data.sheets.get(REVIEW))
    calc = Calculation()
    for r in data.rows:
        try:
            require_formula(sheet, r, 10, row_amount(r + 1))
            state = decisions.resolve(sheet, r)
            calc.states[r] = state
            if state != "计入":
                continue
            item = _product(sheet, r, data.code(r), data.sheets.get(RATES))
            calc.items[r] = item
            if item.unit == "平方":
                calc.area += item.quantity
        except ValueError as exc:
            calc.errors[r] = str(exc)
    for r in data.fees:
        try:
            item = _extra_item(sheet, r, data.end, calc.area)
            if item is not None:
                calc.items[r] = item
        except ValueError as exc:
            calc.errors[r] = str(exc)
    return calc


def as_snapshot(data: Form, calc: Calculation) -> Snapshot:
    if calc.errors:
        more = "（仅显示前 5 条）" if len(calc.errors) > 5 else ""
        raise ValueError(
            f"请先在内部报价表修正 {len(calc.errors)} 项并保存{more}。\n"
            + "\n".join(list(calc.errors.values())[:5])
        )
    if not calc.counts["计入"]:
        raise ValueError("没有已计入的产品。请先核对内部工作簿，在处理列或分组复核中确认要报价的明细并保存。")
    sheet = data.printed
    customer = constant(sheet, 3, 2)
    if customer == "多位客户，请分开核对" or "按文件名推断" in customer:
        customer = ""
    identity = Identity(company=constant(sheet, 3, 9), contact=constant(sheet, 4, 9), customer=customer)
    offer = Offer(identity, tuple(calc.items.values()))
    if offer.total >= 10**12:
        raise ValueError("报价合计过大，请复核尺寸、单价和数量。")
    return Snapshot(data.path, data.digest, offer, calc.counts["待核"], calc.counts["排除"])


def read_offer(path: Path) -> Snapshot:
    """只读取标准页，不依赖 Excel，也不打开外链。一个计入行缺价时整个客户单停止生成。"""
    data = read_form(path)
    snapshot = as_snapshot(data, calculate(data))
    verify_snapshot(snapshot)
    return snapshot
