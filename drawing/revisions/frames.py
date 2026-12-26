# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""同一份报价中的图框对照。只报告可观察差异，不推断有效版，也不改动计价决定。"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from cutlist_parser import code_key, numeric_text
from quote_data import date_value, natural_key, number

from .pairing import Key, pairs

FIELDS = ("名称", "尺寸", "件数", "单位", "数量来源", "工艺", "产品要求", "提示")


def _d(value):
    parsed = date_value(value)
    return parsed.isoformat()[:10] if isinstance(parsed, date) else str(parsed or "")


@dataclass(frozen=True)
class FramePart:
    quote: int  # Excel 行号
    client: str
    code: str
    frame: str
    day: str
    status: str
    name: str
    size: tuple
    quantity: float | None
    unit: str
    counting: str
    process: str
    requirements: str
    reason: str

    @property
    def values(self):
        return (
            self.name,
            self.size,
            self.quantity,
            self.unit,
            self.counting,
            self.process,
            self.requirements,
            self.reason.replace("版本冲突 " + self.frame, "").strip("， "),
        )

    @property
    def measurement(self):
        dims = " × ".join(numeric_text(x) if x is not None else "?" for x in self.size)
        count = numeric_text(self.quantity) if self.quantity is not None else "?"
        return f"{dims}    /    {count} 件"

    @property
    def spec(self):
        return f"{self.name or '缺名称'}    {self.measurement}"

    @property
    def metadata(self):
        return "　".join(
            v
            for v in (self.day, self.unit, self.counting, self.process, self.requirements, self.values[-1])
            if v
        )


@dataclass(frozen=True)
class Delta:
    left: FramePart | None
    right: FramePart | None
    fields: tuple[str, ...]
    evidence: str

    @property
    def label(self):
        return "、".join(self.fields) if self.fields else "相同"

    @property
    def detail(self):
        if not self.left or not self.right:
            return self.evidence
        a, b = self.left, self.right
        changes = []
        for col, old, new in zip(FIELDS, a.values, b.values, strict=True):
            if old == new:
                continue
            if col == "尺寸":
                for field, x, y in zip("长宽厚", old, new, strict=True):
                    if x != y:
                        changes.append(
                            f"{field} {'+' if y > x else ''}{numeric_text(y - x)} mm"
                            if x is not None and y is not None
                            else field + "缺值"
                        )
            elif col == "件数" and old is not None and new is not None:
                changes.append(f"件数 {'+' if new > old else ''}{numeric_text(new - old)}")
            else:
                changes.append(
                    f"{col} {old if old is not None and old != '' else '空'} → {new if new is not None and new != '' else '空'}"
                )
        return "\n".join(changes)


@dataclass(frozen=True)
class FramePair:
    a: tuple[FramePart, ...]
    b: tuple[FramePart, ...]
    kind: str

    @property
    def title(self):
        left, right = self.a[0], self.b[0]
        return f"{left.code or '无编号'}    {left.frame} ↔ {right.frame}    {self.kind}"

    def compare(self):
        lookup = {p.quote: p for group in (self.a, self.b) for p in group}
        # 先按客户及编号分组。两边是待比较的图框，不再按不同图框号拆开匹配范围。
        before, after = [
            {p.quote: Key(p.client, code_key(p.code), "", p.values) for p in group}
            for group in (self.a, self.b)
        ]
        result = [
            Delta(lookup[i], lookup[j], changes, why) for i, j, changes, why in pairs(before, after, FIELDS)
        ]
        for i in before:
            result.append(Delta(lookup[i], None, ("仅左侧",), "右侧无唯一对应项，请核对缺件或重名。"))
        for j in after:
            result.append(Delta(None, lookup[j], ("仅右侧",), "左侧无唯一对应项，请核对缺件或重名。"))
        return sorted(result, key=lambda d: (not d.fields, (d.left or d.right).quote))


def comparisons(parts):
    """同号冲突按客户和日期隔离。无编号只归并整框明细多重集相同者。"""
    numbered = defaultdict(lambda: defaultdict(list))
    unnamed = defaultdict(list)
    for p in parts:
        if not p.frame:
            continue
        if not p.code:
            unnamed[p.client, p.frame, p.day].append(p)
        elif "冲突" in p.status:
            numbered[p.client, code_key(p.code), p.day][p.frame].append(p)
    same = defaultdict(list)
    for (client, _, _), items in unnamed.items():
        signature = frozenset(Counter(p.values for p in items).items())
        same[client, signature].append(items)

    def compare_sets(groups, kind):
        for group in groups:
            if len(group) < 2:
                continue
            # 选行数最少的一框作固定对照，所有配对的总行数不超过输入的两倍。
            ordered = sorted(group, key=lambda g: (len(g), natural_key(g[0].frame)))
            left = tuple(ordered[0])
            for other in ordered[1:]:
                yield FramePair(left, tuple(other), kind)

    yield from compare_sets((g.values() for g in numbered.values()), "同号冲突")
    yield from compare_sets(same.values(), "无编号明细相同")


def from_lines(lines, start):
    for r, line in enumerate(lines, start):
        src = line.source
        yield FramePart(
            r,
            src.get("客户姓名", ""),
            line.code,
            line.frame,
            _d(src.get("下单日期")),
            src.get("版本状态", ""),
            line.name,
            tuple(line.size),
            line.pieces,
            line.unit,
            src.get("数量来源", ""),
            src.get("备注/工艺", ""),
            src.get("产品名称/总要求", ""),
            line.reason,
        )


def from_pricing(editor):
    """从当前核价草稿取实际尺寸、件数和名称，引用台账中的图框、工艺和来源。"""
    printed = editor.data.printed
    for row in editor.data.rows:
        frame = editor.evidence(row, 4)
        if not frame:
            continue
        yield FramePart(
            row + 1,
            editor.evidence(row, 21),
            editor.evidence(row, 3),
            frame,
            _d(editor.evidence(row, 1)),
            editor.evidence(row, 17),
            printed.cell(row, 2),
            tuple(number(printed.cell(row, k), dim=True) for k in (3, 4, 5)),
            number(printed.cell(row, 6), quantity=True),
            printed.cell(row, 8),
            editor.evidence(row, 19),
            editor.evidence(row, 15),
            editor.evidence(row, 22),
            editor.evidence(row, 16),
        )
