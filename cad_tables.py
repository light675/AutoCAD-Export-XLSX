# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从成排的 CAD 文字和命名块属性恢复表格，不把目录、材料和设备外形计入报价。"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field, replace

from cutlist_parser import (
    FORMULA_RE,
    normalize_text,
    parse_block_cutlist,
    parse_valid_date,
)
from dxf_reader import Drawing, NativeTable, TextItem

INDEX_COLUMNS = ["序号", "图号", "图名", "图幅", "比例", "布局", "图层", "文字Handle"]
MATERIAL_COLUMNS = ["材料编号", "材料名称", "规格", "使用部位/说明", "等级", "布局", "图层", "文字Handle"]
REFERENCE_COLUMNS = ["布局", "图层", "原始标注", "文字Handle", "X", "Y"]
TEXT_COLUMNS = ["布局", "图层", "来源", "文字内容", "文字Handle", "X", "Y"]

_SHEET = re.compile(r"[A-Z]{1,5}[-.]\d{1,5}(?:[-.]\d{1,4})*[A-Z]?", re.I)
_PAPER = re.compile(r"[AB][0-5](?:\+|[x×*]\d+)?", re.I)
_MATERIAL = re.compile(r"([A-Z]{1,4})[\s_-]+(\d{1,4}[A-Z]?)", re.I)
_GRADE = re.compile(r"[A-D][012]?\s*级", re.I)
_SPEC = re.compile(r"\d\s*(?:mm|cm|毫米|公分|厚|[*x×]\s*\d)", re.I)
_EQUIPMENT = re.compile(r"(?:W|宽)\s*[:=]?\s*\d[\d.]*\s*(?:mm)?\s*[*x×]\s*(?:D|深).*?[*x×]\s*(?:H|高)", re.I)

# 表格和块属性采用同一套字段。仅将同时有三个尺寸及数量的记录作为拆单行。
_ALIASES = {
    "name": ("部件名称", "板件名称", "名称", "品名", "产品名称", "name", "partname"),
    "code": ("部件编号", "板件编号", "编号", "代号", "编码", "code", "partno"),
    "length": ("长度", "长", "length", "l"),
    "width": ("宽度", "宽", "width", "w"),
    "thickness": ("厚度", "厚", "thickness", "t"),
    "size": ("规格", "尺寸", "规格尺寸", "长×宽×厚", "长*宽*厚", "长x宽x厚", "size", "l*w*t", "lxwxt"),
    "quantity": ("数量", "件数", "块数", "qty", "quantity"),
    "note": ("备注", "工艺", "说明", "note"),
    "date": ("日期", "下单日期", "下单时间", "date"),
    "client": ("客户", "客户姓名", "客户名称", "client"),
}
_KEYS = {alias: k for k, aliases in _ALIASES.items() for alias in aliases}
_REQUIRED = {"length", "width", "thickness", "quantity"}


@dataclass
class Tables:
    index: list[dict] = field(default_factory=list)
    materials: list[dict] = field(default_factory=list)
    references: list[dict] = field(default_factory=list)
    cuts: list[tuple[TextItem, dict]] = field(default_factory=list)
    rejected: list[tuple[TextItem, str]] = field(default_factory=list)
    text_items: list[TextItem] = field(default_factory=list)
    table_cells: set[str] = field(default_factory=set)


def field_key(text: str) -> str:
    key = re.sub(r"[\s_()（）/]", "", normalize_text(text).lower())
    return _KEYS.get(re.sub(r"(?:mm|毫米|件|块)$", "", key), "")


def text_rows(items: list[TextItem]) -> list[list[TextItem]]:
    """按字高容差聚类，避免用固定坐标或固定图幅尺寸。"""
    rows: list[list[TextItem]] = []
    for t in sorted(items, key=lambda p: (-p.y, p.x)):
        if not rows or abs(rows[-1][0].y - t.y) > 0.85 * min(t.height, rows[-1][0].height):
            rows.append([])
        rows[-1].append(t)
    for row in rows:
        row.sort(key=lambda p: p.x)
    return rows


def text_record(drawing: Drawing, t: TextItem) -> dict:
    return {
        "布局": drawing.layout,
        "图层": t.layer,
        "来源": t.source,
        "文字内容": t.text,
        "文字Handle": t.handle,
        "X": round(t.x, 3),
        "Y": round(t.y, 3),
    }


def _split_equipment(table: Tables, drawing: Drawing, t: TextItem):
    """同一 MTEXT 可包含设备外形和真实板件，按行分开保留。"""
    if not _EQUIPMENT.search(normalize_text(t.text)):
        table.text_items.append(t)
        return
    remaining = []
    for raw in re.split(r"[\n;；]", t.text):
        line = normalize_text(raw)
        matches = list(FORMULA_RE.finditer(line))
        equipment = [m for m in matches if _EQUIPMENT.search(m[0])]
        for m in reversed(equipment):
            row = text_record(drawing, t)
            row["原始标注"] = raw.strip() if len(matches) == 1 else m[0]
            table.references.append(row)
            line = line[: m.start()] + " " + line[m.end() :]
        if not equipment or len(matches) > len(equipment):
            remaining.append(line if equipment else raw)
    if any(s.strip() for s in remaining):
        table.text_items.append(replace(t, text="\n".join(remaining)))


def _schedule_row(table: Tables, row: list[TextItem], drawing: Drawing):
    values = [normalize_text(t.text).strip() for t in row]
    anchor = row[0]
    if values[0].isdecimal():
        if len(row) < 4 or not _SHEET.fullmatch(values[1]) or not _PAPER.fullmatch(values[3]):
            return
        scale = ""
        if len(row) > 4 and re.fullmatch(r"[\d.]+\s*:\s*[\d.]+|A\.?S\.?|见图|不详|NTS", values[4], re.I):
            scale = values[4]
        table.index.append(
            dict(
                zip(
                    INDEX_COLUMNS,
                    (
                        values[0],
                        values[1],
                        row[2].text.strip(),
                        values[3],
                        scale,
                        drawing.layout,
                        anchor.layer,
                        anchor.handle,
                    ),
                )
            )
        )
        return

    code = _MATERIAL.fullmatch(values[0])
    if not code or any(_PAPER.fullmatch(s) for s in values[1:3]):
        return
    cells = []
    for other, value in zip(row[1:], values[1:]):
        if (
            other.x - anchor.x > anchor.height * 78
            or _MATERIAL.fullmatch(value)
            or _PAPER.fullmatch(value)
            or value.isdecimal()
            or value.endswith("部分")
        ):
            break
        cells.append(value)
    if not cells or row[1].x - anchor.x > 26 * anchor.height or _GRADE.fullmatch(cells[0]):
        return
    # 对连字符编号，额外要求同行有等级或规格，避免图号被读作材料。
    specs, usage, grades = [], [], []
    for value in dict.fromkeys(cells[1:]):
        dest = grades if _GRADE.fullmatch(value) else specs if _SPEC.search(value) else usage
        dest.append(value)
    if not grades and not specs and not re.search(r"\s", values[0]):
        return
    table.materials.append(
        dict(
            zip(
                MATERIAL_COLUMNS,
                (
                    f"{code[1].upper()}-{code[2]}",
                    cells[0],
                    "、".join(specs),
                    "、".join(usage),
                    "、".join(grades),
                    drawing.layout,
                    anchor.layer,
                    anchor.handle,
                ),
            )
        )
    )


def _has_dimensions(keys):
    return _REQUIRED.issubset(keys) or {"size", "quantity"} <= set(keys)


def _cut(table: Tables, anchor: TextItem, record: dict, group=""):
    raw = "  ".join(record.values())
    if not _has_dimensions(record) or not record.get("quantity"):
        table.rejected.append((anchor, raw))
        return
    qty = normalize_text(record["quantity"]).strip()
    if _REQUIRED <= record.keys():
        dims = [normalize_text(record[k]).strip() for k in ("length", "width", "thickness")]
        if not all(re.fullmatch(r"\d+(?:\.\d+)?\s*(?:mm|毫米)?", s, re.I) for s in dims):
            table.rejected.append((anchor, raw))
            return
        spec = "*".join(dims)
    else:
        spec = normalize_text(record["size"]).strip()
    if _EQUIPMENT.search(spec):
        table.rejected.append((anchor, raw))
        return
    formula = spec + "=" + qty
    match = FORMULA_RE.fullmatch(formula)
    rows, _ = parse_block_cutlist(formula)
    if not match or len(rows) != 1:
        table.rejected.append((anchor, raw))
        return
    item = rows[0]
    item.update(
        name=record.get("name", ""),
        code=record.get("code", ""),
        raw=raw,
        note=record.get("note", ""),
        date=parse_valid_date(record.get("date", "")),
        client=record.get("client", ""),
        group=group or anchor.handle,
    )
    table.cuts.append((anchor, item))


def _native_rows(table: Tables, native: NativeTable):
    columns = []
    for count, row in enumerate(native.rows, 1):
        keys = [field_key(value) for value in row]
        if _has_dimensions(keys):
            columns = keys
            continue
        if not columns or not any(row):
            continue
        record = {key: value for key, value in zip(columns, row) if key}
        if not any(record.get(k) for k in ("length", "width", "thickness", "size")):
            continue
        origin = native.anchor
        anchor = replace(origin, handle=f"{origin.handle}/R{count}")
        _cut(table, anchor, record, origin.handle)


def _grid(table: Tables, rows: list[list[TextItem]]):
    columns = []
    previous_y = 0
    for row in rows:
        header = [(t.x, field_key(t.text)) for t in row if field_key(t.text)]
        if _has_dimensions({key for x, key in header}):
            columns = header
            group = row[0].handle
            previous_y = row[0].y
            continue
        if not columns:
            continue
        if previous_y - row[0].y > 10 * row[0].height:
            columns = []
            continue
        # 多张表可以左右并列。每个字段映射至最近的表头，不把空列向左挤。
        records = defaultdict(dict)
        anchors = {}
        sizes = {}
        seen = set()
        index = 0
        for j, (x, key) in enumerate(columns):
            if key in seen:
                index += 1
                seen.clear()
            seen.add(key)
            left = (columns[j - 1][0] + x) / 2 if j else x - row[0].height * 8
            right = (columns[j + 1][0] + x) / 2 if j + 1 < len(columns) else x + row[0].height * 12
            cells = [t for t in row if left <= t.x < right]
            if cells:
                anchors.setdefault(index, cells[0])
                records[index][key] = " ".join(t.text.strip() for t in cells)
                if key == "size":
                    sizes[index] = [t.handle for t in cells]
        for index, record in records.items():
            if len(_REQUIRED.intersection(record)) >= 2 or "size" in record:
                previous_y = row[0].y
                _cut(table, anchors[index], record, f"{group}-{index}")
                if "size" in record:
                    # 单元格内的规格由对应的数量列补齐，后续不能再按裸尺寸重复计入。
                    table.table_cells.update(sizes[index])


def extract_tables(drawing: Drawing) -> Tables:
    result = Tables()
    layers = defaultdict(list)
    for t in drawing.texts:
        _split_equipment(result, drawing, t)
        if "\n" not in t.text and t.source != "块属性":
            layers[t.layer].append(t)
    for items in layers.values():
        rows = text_rows(items)
        # 并排表格的行高可能不同。以每一行的编号为基准，避免相邻表的坐标造成错行。
        ordered = sorted(items, key=lambda t: t.y)
        ys = [t.y for t in ordered]
        for t in items:
            value = normalize_text(t.text).strip()
            if not (value.isdecimal() or _MATERIAL.fullmatch(value)):
                continue
            tolerance = t.height * 1.15
            band = ordered[bisect_left(ys, t.y - tolerance) : bisect_right(ys, t.y + tolerance)]
            right = sorted((p for p in band if t.x < p.x <= t.x + 100 * t.height), key=lambda p: p.x)
            if right:
                _schedule_row(result, [t, *right], drawing)
        _grid(result, rows)
    result.index.sort(key=lambda row: int(row["序号"]))
    for native in drawing.native_tables:
        _native_rows(result, native)
    attr_sizes = set()
    for block in drawing.blocks:
        values = {field_key(k): v for k, v in block.attrs.items() if field_key(k)}
        if _has_dimensions(values):
            anchor = TextItem(*block.points[0], 1, block.name, False, block.handle, block.layer, "块属性表")
            _cut(result, anchor, values)
            if values.get("size"):
                attr_sizes.add((block.handle, values["size"]))
    result.text_items = [
        t
        for t in result.text_items
        if t.handle not in result.table_cells
        and not (t.source == "块属性" and (t.handle.rpartition("/")[0], t.text) in attr_sizes)
    ]
    return result
