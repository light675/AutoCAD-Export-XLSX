# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从内部报价页重建只含已计入行的独立客户单，不复制任何工作表、批注或原文件属性。"""

from __future__ import annotations

import hashlib
from collections import Counter
from decimal import Decimal
from pathlib import Path

from csv_to_quote_xlsx import DATA_START, fee_amount, row_amount, row_quantity
from drawing.billing import line_amount, units_for
from drawing.quote_template import PRINT, RATES
from drawing.tabular import MAX_BYTES, xlsx_sheets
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


def verify_snapshot(snapshot: Snapshot):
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


def _extra_items(sheet, end, items):
    area = sum((item.quantity for item in items if item.unit == "平方"), Decimal(0))
    for pos in range(1, 5):
        r = end + pos
        require_formula(sheet, r, 10, fee_amount(r + 1))
        rate = amount(sheet, r, 9, optional=True)
        if rate is None:
            continue
        if pos == 1 and (r, 7) in sheet.formulas:
            require_formula(sheet, r, 7, f"=H{end + 1}")
            quantity = area
        else:
            quantity = amount(sheet, r, 7)
        name = _name(sheet, r, 0)
        unit = constant(sheet, r, 8)
        if not unit or len(unit) > 6:
            raise ValueError(f"报价页 I{r + 1} 请核对费用单位。")
        yield Item("", name, "", None, unit, quantity, rate, line_amount(rate, quantity), fee=True)


def read_offer(path: Path) -> Snapshot:
    """只读取标准页，不依赖 Excel，也不打开外链。一个计入行缺价时整个客户单停止生成。"""
    path = Path(path).absolute()
    digest = fingerprint(path)
    source = xlsx_sheets(path, titles={PRINT, RATES, REVIEW}, track_numbers=True)
    sheets = {s.title: s for s in source if not s.hidden}
    if PRINT not in sheets:
        raise ValueError("需要带有「报价表（打印版）」的完整工作簿。请先在工作台导出并保存单价。")
    sheet = sheets[PRINT]
    end = verify_print(sheet)
    decisions = Decisions(sheets.get(REVIEW))
    merged = _merged_codes(path, sheet, end)
    counts = Counter()
    items = []
    errors = []
    for r in range(DATA_START - 1, end):
        try:
            require_formula(sheet, r, 10, row_amount(r + 1))
            state = decisions.resolve(sheet, r)
            counts[state] += 1
            if state != "计入":
                continue
            code = merged.get(r) or constant(sheet, r, 1)
            items.append(_product(sheet, r, code, sheets.get(RATES)))
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        more = "（仅显示前 5 条）" if len(errors) > 5 else ""
        raise ValueError(f"请先在内部报价表修正 {len(errors)} 项并保存{more}。\n" + "\n".join(errors[:5]))
    if not items:
        raise ValueError("没有已计入的产品。请先核对内部工作簿，在处理列或分组复核中确认要报价的明细并保存。")
    items.extend(_extra_items(sheet, end, tuple(items)))
    customer = constant(sheet, 3, 2)
    if customer == "多位客户，请分开核对" or "按文件名推断" in customer:
        customer = ""
    identity = Identity(company=constant(sheet, 3, 9), contact=constant(sheet, 4, 9), customer=customer)
    offer = Offer(identity, tuple(items))
    if offer.total >= 10**12:
        raise ValueError("报价合计过大，请复核尺寸、单价和数量。")
    snapshot = Snapshot(path, digest, offer, counts["待核"], counts["排除"])
    verify_snapshot(snapshot)
    return snapshot
