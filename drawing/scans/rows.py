# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按空间恢复扫描表格。缺格留空，不把右边的数字左移，不向下继承上一行名称。"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from cutlist_parser import dimension_pair, normalize_text, parse_block_cutlist
from drawing.columns import DIMS, Field, dimension_header, identify
from quote_data import expand_spec, number

from .columns import sections
from .spacing import merged_quantities
from .types import Word


@dataclass
class Reading:
    words: list[Word]
    kind: str
    rows: list[dict]
    warning: str = ""
    pair: dict | None = None
    context: tuple[int, ...] = ()
    inferred: str = ""

    @property
    def raw(self):
        return " ".join(w.text for w in self.words)

    @property
    def confidence(self):
        return min(w.score for w in self.words)

    @property
    def bounds(self):
        return (
            min(w.x1 for w in self.words),
            min(w.y1 for w in self.words),
            max(w.x2 for w in self.words),
            max(w.y2 for w in self.words),
        )


def without_fragments(words: list[Word]) -> list[Word]:
    """切片边缘偶尔会单独识别出长串中的尾字。必须同时满足文字和空间包含关系。"""
    buckets = defaultdict(list)
    retained = []
    for word in sorted(words, key=lambda w: (-w.width, -w.score)):
        value = "".join(unicodedata.normalize("NFKC", word.text).split())
        candidates = (
            item for key in range(int(word.cy // 48) - 1, int(word.cy // 48) + 2) for item in buckets[key]
        )
        for other, text in candidates:
            if (
                not value
                or value not in text
                or abs(word.cy - other.cy) > min(word.height, other.height) * 0.3
            ):
                continue
            overlap = min(word.x2, other.x2) - max(word.x1, other.x1)
            if overlap > 0.75 * word.width and 0.5 * other.height <= word.height <= 1.8 * other.height:
                break
        else:
            retained.append(word)
            buckets[int(word.cy // 48)].append((word, value))
    return sorted(retained, key=lambda w: (w.cy, w.cx))


def lines(words: list[Word]) -> list[list[Word]]:
    """使用当前行中位数，不按全页固定行距。竖标单列以免吞并邻行。"""
    groups, upright = [], []
    for word in sorted(words, key=lambda w: w.cy):
        if word.height > 1.7 * word.width and len(word.text) > 1:
            upright.append([word])
            continue
        if groups:
            recent = groups[-1][-11:]
            height = median(w.height for w in recent)
            y = median(w.cy for w in recent)
            if abs(word.cy - y) < 0.52 * min(height, word.height):
                groups[-1].append(word)
                continue
        groups.append([word])
    return [sorted(row, key=lambda w: w.cx) for row in sorted(groups + upright, key=lambda g: g[0].cy)]


def _boundaries(row):
    result = []
    for word, field in zip(row, (identify(w.text) for w in row)):
        if field:
            result.append((word.cx, field))
        else:
            # 未知表头占据的位置仍然保留，避免单价或序号被误当成数量。
            result.append((word.cx, Field("")))
    keys = [field.key for _, field in result if field.key]
    if not dimension_header(keys) or len(keys) != len(set(keys)):
        return None
    return result


def read_single_row(row: list[Word], labels: list[Word]) -> Reading:
    """局部框选保留原图坐标，可对照同页可见表头再解析一次。"""
    if labels and len(row) > 1 and (header := _boundaries(labels)):
        result = _structured(row, header)
        if result:
            return result
    return _free(row)


def _cells(words, header):
    entries = defaultdict(list)
    columns = [center for center, _ in header]
    for w in words:
        index = min(range(len(columns)), key=lambda i: abs(columns[i] - w.cx))
        center, field = header[index]
        if not field.key:
            continue
        if index == 0 and w.cx < center - 0.65 * (columns[1] - center):
            continue
        if index == len(columns) - 1 and w.cx > center + 0.65 * (center - columns[-2]):
            continue
        entries[field.key].append(field.format(normalize_text(w.text).strip()))
    return entries


def _structured(row: list[Word], header) -> Reading | None:
    cells = _cells(row, header)
    fields = {k: " ".join(parts) for k, parts in cells.items()}
    if fields.get("部件名称", "") in ("合计", "总计", "小计", "汇总"):
        return None
    if "规格" in fields:
        expand_spec(fields)
    dims = [number(fields.get(k), dim=True) for k in DIMS]
    # 不能凭一串数字猜一行，至少存在两边或一个明确的规格。
    if sum(v is not None for v in dims) < 2:
        if "规格" in fields and dimension_pair(fields["规格"]):
            return Reading(row, "二项标注", [], "缺少第三边", dimension_pair(fields["规格"]))
        return None
    needs = []
    for k, v in zip(DIMS, dims):
        if v is None or v <= 0 or len(cells.get(k, ())) > 1:
            needs.append(k)
            fields[k] = ""
        else:
            fields[k] = str(v)
    qty = number(fields.get("数量"), quantity=True)
    if qty is None or qty <= 0 or len(cells.get("数量", ())) > 1:
        needs.append("数量")
        fields["数量"] = ""
    else:
        fields["数量"] = str(qty)
    if not fields.get("部件名称"):
        needs.append("部件名称")
    fields["数量来源"] = "扫描表格" if fields["数量"] else "缺失"
    fields["类别"] = "板件/线条"
    # 扫描图里的单价、联系方式和历史日期留在原文中，不进入报价和客户资料。
    allowed = (*DIMS, "部件名称", "部件编号", "数量", "数量来源", "类别", "备注/工艺", "疑似待复核/提示")
    notice = "请核对" + "、".join(needs) if needs else ""
    return Reading(row, "表格", [{k: fields[k] for k in allowed if k in fields}], notice)


def _free(row: list[Word]) -> Reading:
    raw = " ".join(w.text for w in row)
    if merged_quantities(raw):
        return Reading(row, "原文", [], "多段尺寸和件数可能连写，未拆分数字，请对照原图补录")
    parsed, rejected = parse_block_cutlist(raw)
    if parsed:
        result = []
        for part in parsed:
            qty_missing = part["qty_src"] == "未写默认1"
            result.append(
                {
                    "部件编号": part["code"],
                    "部件名称": part["name"],
                    "类别": part["item_type"],
                    "长(mm)": part["L"],
                    "宽(mm)": part["W"],
                    "厚(mm)": part["T"],
                    "数量": "" if qty_missing else part["qty"],
                    "数量来源": "缺失" if qty_missing else part["qty_src"],
                    "备注/工艺": part["note"],
                    "疑似待复核/提示": part["flags"],
                }
            )
        warning = "未读到明确数量" if any(x["数量"] == "" for x in result) else ""
        return Reading(row, "标注", result, warning)
    if pair := dimension_pair(raw):
        return Reading(row, "二项标注", [], "尺寸方向与第三边待核", pair)
    warning = "有尺寸符号但未还原为完整明细" if rejected or re.search(r"\d\s*[×*xX]\s*\d", raw) else ""
    return Reading(row, "原文", [], warning)


def _read_column(group: list[list[Word]]) -> list[Reading]:
    header = None
    previous = 0.0
    result = []
    for row in group:
        height = median(w.height for w in row)
        mid = median(w.cy for w in row)
        titles = _boundaries(row)
        if titles:
            header = titles
            previous = mid
            result.append(Reading(row, "表头", []))
            continue
        if len(row) > 1 and header and mid - previous <= height * 4.5:
            structured = _structured(row, header)
            if structured:
                result.append(structured)
                previous = mid
                continue
            if sum(bool(re.search(r"\d", w.text)) for w in row) >= 2:
                record = _free(row)
                if not record.rows and not record.warning:
                    record.warning = "表格字段缺失或错位，保留原文"
                result.append(record)
                continue
        # 在散排图纸中，为相隔很远的标注分组，避免拼出跨图框的伪公式。
        section = []
        for word in row:
            if section and word.x1 - section[-1].x2 > height * 4.5:
                result.append(_free(section))
                section = []
            section.append(word)
        if section:
            result.append(_free(section))
    return result


def readings(words: list[Word]) -> list[Reading]:
    """不同栏位独立记录表头与上一行位置。按从上到下、从左到右排列证据。"""
    groups = sections(lines(words))
    if len(groups) > 1:
        # 切栏前，同一组数字可能被另一张表的行中心拆开，必须在栏内重新归行。
        groups = [lines([word for row in group for word in row]) for group in groups]
    result = [item for group in groups for item in _read_column(group)]
    if len(groups) > 1:
        result.sort(key=lambda r: (sum(w.cy for w in r.words) / len(r.words), r.bounds[0]))
    return result
