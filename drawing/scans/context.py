# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在一页内关联多行下料标注。仅补充候选的编号或名称，永远不借用相邻的数值。"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from cutlist_parser import (
    PART_CODE_RE,
    SHORT_SUBNAMES,
    code_key,
    extract_part_code,
    normalize_text,
    parse_block_cutlist,
)
from drawing.naming.terms import terms

from .rows import Reading

_STOP = re.compile(
    r"客户|日期|地址|电话|联系人|公司|图号|审核|材料表|比例|合计|小计|备注|版本|作废|"
    r"待定|注意|说明|预留|开槽|打孔|安装|尺寸参考|^[:=（(]|[？?]|[0-9]{9,}"
)
_LABEL = re.compile(
    r"板|柜|抽屉|竖线|弧线|横线|脚线|收口线|立枋|线条|墙线|横枋|立线|弧形|过道|床头|窗台|桌台|卡条|门套|墙面"
)
_LIMIT = 14


@dataclass
class _Entry:
    index: int
    line: Reading
    x: float
    y: float
    h: float

    @classmethod
    def of(cls, index, entry):
        x1, y1, _, y2 = entry.bounds
        return cls(index, entry, x1, (y1 + y2) / 2, max(1, median(w.height for w in entry.words)))

    def follows(self, previous, dividers):
        gap = self.y - previous.y
        short = min(self.h, previous.h)
        tall = max(self.h, previous.h)
        if (
            tall > 1.9 * short
            or not 0.56 * short < gap < 2.65 * short
            or abs(self.x - previous.x) > 0.95 * short
        ):
            return False
        # 横线只需切到两行左端的共同投影，避免右栏表格的横线妨碍本栏。
        left = max(self.x, previous.x)
        return not any(previous.y < y < self.y and x1 < left + short and x2 > left for x1, y, x2 in dividers)


def _eligible(line):
    raw = normalize_text(line.raw).strip()
    if line.kind not in {"原文", "标注"} or len(raw) > 150 or line.confidence < 0.65:
        return False
    if any(w.height > 1.7 * w.width and len(w.text) > 1 for w in line.words):
        return False
    if line.kind == "标注":
        return len(line.rows) == 1
    if _STOP.search(raw) or len(raw) > 32 or line.warning:
        return False
    codes = {code_key(match[1]) for match in PART_CODE_RE.finditer(raw)}
    if len(codes) > 1:
        return False
    return bool(extract_part_code(raw) or terms(raw) or _LABEL.search(raw))


def _combine(block):
    if len(block) < 2 or not any(e.line.kind == "原文" for e in block):
        return
    texts = [e.line.raw.strip() for e in block]
    candidates, _ = parse_block_cutlist("\n".join(texts))
    by_line = defaultdict(list)
    for p in candidates:
        by_line[p["line_index"]].append(p)
    last_title = None
    conflict = False
    for pos, entry in enumerate(block):
        line = entry.line
        code = extract_part_code(normalize_text(texts[pos]))
        if line.kind == "原文":
            if code and last_title is not None:
                # 同段有两个不同的孤立编号，无法确定下方的明细属于哪一个。
                last = extract_part_code(normalize_text(texts[last_title]))
                if last and code_key(code) != code_key(last) and block[pos - 1].line.kind == "原文":
                    conflict = True
            if code or last_title is None:
                last_title = pos
            continue
        if code:
            conflict = False
            last_title = pos
            continue
        if last_title is None or conflict or len(by_line[pos]) != 1:
            continue
        part = by_line[pos][0]
        record = line.rows[0]
        if any(
            str(part[src]) != str(record[dst])
            for src, dst in (("L", "长(mm)"), ("W", "宽(mm)"), ("T", "厚(mm)"))
        ):
            continue
        links = [e.index for e in block[last_title:pos] if e.line.kind == "原文"]
        if not links:
            continue
        changed = []
        before = record.get("部件名称", "")
        proposal = part.get("name", "").strip()
        if part["code"] and not record.get("部件编号"):
            record["部件编号"] = part["code"]
            changed.append("编号")
        if (
            proposal
            and len(proposal) <= 60
            and not _STOP.search(proposal)
            and (_LABEL.search(proposal) or terms(proposal))
            and (not before or before in SHORT_SUBNAMES and proposal.endswith(" / " + before))
        ):
            record["部件名称"] = proposal
            changed.append("名称")
        if changed:
            if "名称" in changed and not before:
                # 名称可能含来自上一条公式的子部件名，保留该条定位依据。
                previous = next((e for e in reversed(block[last_title:pos]) if e.line.rows), None)
                if (
                    previous
                    and previous.line.rows[0].get("部件名称")
                    and previous.line.rows[0]["部件名称"] in proposal
                ):
                    links.append(previous.index)
            line.context = tuple(sorted(set([links[0], *links[-3:]])))
            line.inferred = "、".join(changed)


def link_titles(entries: list[Reading], dividers=()) -> None:
    """只沿唯一的连续行链回溯，不从表格、上一页、竖标或相隔较远的文字取得名称。"""
    active = []
    for i, line in sorted(enumerate(entries, 1), key=lambda item: item[1].bounds[1]):
        cur = _Entry.of(i, line)
        keep = []
        for block in active:
            if cur.y - block[-1].y > 3 * block[-1].h or len(block) >= _LIMIT:
                _combine(block)
            else:
                keep.append(block)
        active = keep
        if len(active) > 96:
            # 极密页宁可仅列出原文。避免大量无关横排文字引起二次方搜索。
            return
        previous = [b for b in active if cur.follows(b[-1], dividers)]
        usable = _eligible(line)
        if len(previous) == 1 and usable:
            previous[0].append(cur)
            continue
        for block in previous:
            _combine(block)
            active.remove(block)
        if usable:
            active.append([cur])
    for block in active:
        _combine(block)
