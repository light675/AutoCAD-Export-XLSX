# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""读取可追溯的下料表。既有报价按行号配对，禁止把台账和打印页重复计入。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from drawing.columns import DIMS, Field
from drawing.naming.types import needs_name
from drawing.part_table import IGNORE_TITLES, TOTALS, Header, cell_text, locate, row_data
from drawing.quote_template import LEDGER, PRINT, RATES, RateLinks
from drawing.tabular import Sheet, read_sheets
from quote_data import number

PRICE_FIELDS = (*DIMS, "数量", "单价", "规格", "单位", "处理", "部件编号", "部件名称")
CONTEXT = ("部件编号", "客户姓名", "部件名称", "图框ID", "材料")


@dataclass
class Imported:
    rows: list[dict]
    sheet: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class Section:
    grid: Sheet
    header: Header
    fields: dict[int, Field]

    @property
    def name(self):
        return self.grid.title

    def columns(self, key):
        return [i for i, f in self.fields.items() if f.key == key]

    def prefer_count(self):
        """旧式打印单同时有“件数”和按单位折算的“数量”，不可将平方数当件数。"""
        columns = self.columns("数量")
        if len(columns) < 2:
            return
        top = self.header.row - 1
        pieces = [c for c in columns if self.grid.cell(top, c).strip() == "件数"]
        if len(pieces) == 1 and self.name == PRINT:
            for c in columns:
                if c != pieces[0]:
                    self.fields.pop(c)
            return
        raise ValueError(f"工作表「{self.name}」有多个数量列，请保留一个件数列。")

    def validate(self):
        self.prefer_count()
        for key in PRICE_FIELDS:
            if len(self.columns(key)) > 1:
                raise ValueError(f"工作表「{self.name}」有重复列「{key}」，请核对表头。")

    def record(self, r):
        data = row_data(self.grid, r, self.fields)
        if self.name == "CSV":
            header = self.grid.rows[self.header.row - 1]
            if (
                any(v.strip() for v in self.grid.rows[r][len(header) :])
                and self.header.data == self.header.row + 1
            ):
                raise ValueError(f"CSV 第 {r + 1} 行超出表头列数，请检查引号和分隔符。")
            # 原 CSV 的版本、图框、核查依据等字段需要原样保留。
            for c, val in enumerate(header):
                name = val.strip()
                if name and not name.startswith("_") and (c not in self.fields or name == "文字图层"):
                    data.setdefault(name, cell_text(self.grid, r, c))
        elif "图层" in data:
            data.setdefault("文字图层", data["图层"])
        return data

    def formulas(self, r):
        return [
            f.key for c, f in self.fields.items() if (r, c) in self.grid.formulas and f.key in PRICE_FIELDS
        ]

    def indices(self):
        for r in range(self.header.data - 1, len(self.grid.rows)):
            cells = self.grid.rows[r]
            if not cells or not any(s.strip() for s in cells):
                continue
            if any(TOTALS.match(v.strip()) for v in cells[:3]):
                continue
            if any(v.strip() for v in cells) and cells == self.grid.rows[self.header.row - 1]:
                continue
            yield r


def _issues(record, *notes):
    record["疑似待复核/提示"] = "，".join(
        dict.fromkeys(filter(None, (record.get("疑似待复核/提示"), *notes)))
    )


def _legacy_group(record):
    """把旧模板中反复打印的日期和状态与实际工艺分开，保留未经删减的原始行。"""
    title = record.get("产品组", "")
    if m := re.fullmatch(r"无编号[-－](F\d+)(?:\s*[(（]\d{8}[)）])?", title):
        record.setdefault("图框ID", m[1])
    if record.get("报价状态") == "整柜按套":
        record.setdefault("类别", "疑似整柜外廓")
    note = record.get("备注/工艺", "")
    parts = note.split(" | ")
    date = record.get("下单日期")
    if date and parts[0] == date:
        parts.pop(0)
        if parts and parts[0] in {"同日多框冲突(待核)", "同日多框冲突（待核）"}:
            record["版本状态"] = parts.pop(0)
        record["备注/工艺"] = " | ".join(parts)
    if note.endswith("…"):
        _issues(record, "旧版工艺已截短，请回看原图")


def _wood_part(record, section):
    """保留出图工作簿的定位信息和计价限制，包括只生成部分板件的试画。"""
    if record.get("构件"):
        record.setdefault("图框ID", record["构件"])
    if record.get("材质饰面"):
        record.setdefault("材料", record["材质饰面"])
    values = [record.get(k) for k in ("墙号", "构件", "材质饰面", "纹理", "备注/工艺")]
    if any(values):
        record["备注/工艺"] = " · ".join(filter(None, values))
    if "试画" in section.grid.cell(0, 0) or record.get("计价复核") == "试画":
        _issues(record, "局部试画，请勿作为完整用量")
    elif record.get("计价复核"):
        _issues(record, "出图待核，请查看交叉核验与原板尺寸")
    if record.get("AI意见") in ("差异", "需复核"):
        _issues(record, "AI 建议复核")


def _finish(record, section, r):
    if section.columns("产品组"):
        _legacy_group(record)
    if section.name in ("DXF 算法", "DWG 实测"):
        _wood_part(record, section)
    if needs_name(record.get("部件名称", "")):
        record["部件名称"] = ""
    status = record.get("处理", "").strip()
    if status in ("排除", "作废", "不计入"):
        _issues(record, "源表已排除")
        record["处理"] = "排除"
    elif status and status not in ("计入", "已确认", "正常"):
        _issues(record, "源表处理为" + status[:40])
    legacy = record.get("报价状态", "")
    if legacy and not legacy.startswith(("正常可报价", "正常", "可报价")):
        _issues(record, legacy)
    if not record.get("原始行"):
        record["原始行"] = " | ".join(
            v for c, v in enumerate(section.grid.rows[r]) if v and (r, c) not in section.grid.formulas
        )[:4000]
    record["识别来源"] = record.get("识别来源") or f"{section.name} 第 {r + 1} 行"
    record["_source_row"] = str(r + 1)
    record["_source_sheet"] = section.name
    return record


def _populate_context(path, section):
    """仅展开真实的单列纵向合并标签。尺寸、数量、价格都不能向下填充。"""
    from drawing.xlsx_xml import protections

    sheet = section.grid
    ranges = protections(path, [sheet.title]).get(sheet.title)
    if ranges is None:
        raise ValueError("不能确认工作表的合并范围。")
    for c1, r1, c2, r2 in ranges.areas:
        start = r1 - 1
        col = c1 - 1
        if c1 != c2 or r1 < section.header.data or (start, col) in sheet.formulas:
            continue
        label = section.fields.get(col)
        if not label or label.key not in CONTEXT:
            continue
        value = cell_text(sheet, start, col)
        if not value:
            continue
        for r in range(r1, min(r2, len(sheet.rows))):
            values = sheet.rows[r]
            if not values or sheet.cell(r, col):
                continue
            if col >= len(values):
                values.extend([""] * (col + 1 - len(values)))
            values[col] = value


def _ordinary(path, section):
    section.validate()
    if path.suffix.casefold() == ".xlsx":
        _populate_context(path, section)
    rows = []
    for r in section.indices():
        values = section.record(r)
        unread = section.formulas(r)
        if not any(values.get(k) for k in (*DIMS, "规格", "数量", "部件名称", "部件编号")) and not unread:
            continue
        if unread:
            _issues(values, "公式未求值，请复核" + "、".join(unread))
        rows.append(_finish(values, section, r))
    return Imported(rows, section.name)


def _same_value(key, first, second):
    if first == second:
        return True
    if key in (*DIMS, "单价", "数量"):
        a, b = (number(v, dim=key in DIMS, quantity=key == "数量") for v in (first, second))
        return a is not None and b is not None and abs(a - b) <= 1e-8
    return False


def _paired(path, printed, ledger, rates):
    """只在两个已识别的标准页之间按显式行号取常量，不解释 XLSX 中的公式。"""
    printed.validate()
    ledger.validate()
    _populate_context(path, printed)
    rows = []
    visited = set()
    linked_prices = 0
    restored = 0
    for r in ledger.indices():
        entry = ledger.record(r)
        address = entry.get("对应报价行", "")
        if not address.isascii() or not address.isdigit() or len(address) > 7:
            raise ValueError(f"台账第 {r + 1} 行没有有效的报价行号。可在导出设置中指定一个工作表。")
        q = int(address) - 1
        if q in visited or q < printed.header.data - 1 or q >= len(printed.grid.rows):
            raise ValueError(f"台账第 {r + 1} 行关联重复或越界，请核对原表。")
        visited.add(q)
        price = printed.record(q)
        for key in ("部件编号", "部件名称", *DIMS, "数量", "单位", "单价", "处理"):
            current = price.get(key)
            old = entry.get(key)
            if key == "部件编号" and (current == "未编号" or current == entry.get("图框ID") and not old):
                continue
            if old and current and not _same_value(key, current, old):
                _issues(entry, f"两页{key}不一致")
            if current:
                entry[key] = current
        if not entry.get("备注/工艺"):
            entry["备注/工艺"] = price.get("备注/工艺", "")
        unknown = printed.formulas(q)
        if "单价" in unknown:
            if (
                printed.columns("单价") == [9]
                and printed.columns("单位") == [8]
                and rates.restore(printed.grid, q, entry)
            ):
                unknown.remove("单价")
                restored += 1
            else:
                linked_prices += 1
        if unknown:
            _issues(entry, "打印页公式未求值，请复核" + "、".join(unknown))
        if not any(price.get(k) for k in (*DIMS, "数量", "规格")):
            _issues(entry, "关联的打印行没有有效尺寸或件数")
        entry["识别来源"] = f"原报价第 {q + 1} 行 · 台账第 {r + 1} 行"
        rows.append(_finish(entry, ledger, r))
    orphans = []
    for r in printed.indices():
        if r not in visited:
            record = printed.record(r)
            if any(record.get(k) for k in DIMS):
                orphans.append(r + 1)
    if orphans:
        raise ValueError(
            f"报价表有 {len(orphans)} 行明细未关联到台账（如第 {orphans[0]} 行），请在设置中指定工作表。"
        )
    notices = [
        f"已按报价行号对应打印版和台账的 {len(rows)} 条明细，只计一次。运费、安装费、折扣及汇总不带入新表。"
    ]
    if ledger.columns("产品组"):
        notices.append("识别到旧版产品合并表。逐行部件名来自「分类」列，原有产品分组保留在原始行。")
    if restored:
        notices.append(
            f"已验证 {restored} 条标准分类单价链接。只读取对应的数字，原表分类单价优先于默认单价。"
        )
    if linked_prices:
        notices.append(f"有 {linked_prices} 个公式单价未沿用。请在新表中核对分类单价和各行处理状态。")
    if not ledger.columns("数量来源"):
        single = sum(number(row.get("数量"), quantity=True) == 1 for row in rows)
        if single:
            notices.append(
                f"旧台账未记录件数来源。{single} 行件数为 1，无法区分原图标注与缺省值。请对照定稿 CSV 或 DXF 核对。"
            )
    return Imported(rows, ledger.name, notices)


def read_parts(path: Path, worksheet: str = "") -> Imported:
    path = Path(path)
    csv = path.suffix.lower() == ".csv"
    selected = "" if csv else worksheet.strip()
    sheets = read_sheets(path)
    visible = {s.title: s for s in sheets if not s.hidden}
    if not selected and {PRINT, LEDGER} <= visible.keys():
        printed, ledger = visible[PRINT], visible[LEDGER]
        one, two = locate(printed), locate(ledger)
        if one and two and any(f.key == "对应报价行" for f in two[1].values()):
            return _paired(path, Section(printed, *one), Section(ledger, *two), RateLinks(visible.get(RATES)))
    sections = {}
    for sheet in visible.values():
        if selected and sheet.title != selected:
            continue
        if not selected and sheet.title in IGNORE_TITLES:
            continue
        found = locate(sheet)
        if found:
            sections[sheet.title] = Section(sheet, *found)
    if not sections:
        prefix = f"工作表「{selected}」不存在、不可见或" if selected else "下料表"
        raise ValueError(prefix + "缺少列。请提供长宽或规格列，并保留编号、名称、数量或备注等表头。")
    if len(sections) > 1:
        options = "、".join(list(sections)[:8])
        raise ValueError(
            f"找到多张明细表（{options}）。为避免重复报价，请在导出设置中指定一张 Excel 工作表。"
        )
    return _ordinary(path, next(iter(sections.values())))
