# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从同一图框的二维下料明细中找出可供人工试拼的矩形柜箱。

缺少左右侧、顶或底时不补造板件。匹配基于实际切料尺寸和名称，
只有唯一的一套四边框架才进入试拼候选。报价行号始终指向原内部表。
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import product

from quote_data import Line

from .model import infer_role

# 名称含以下特征时，长方体通常不能表达其形状或它属于独立零件。
SKIP = re.compile(
    r"抽屉|抽斗|抽面|抽帮|屉帮|拉篮|见光|饰面|饰板|收口|门框|弧|斜|造型|异形|转角|切角|圆角|缺口|[LlＴT]型|drawer|radius|curved",
    re.I,
)
MAX_PER_CASE = 120


@dataclass(frozen=True)
class Cut:
    row: int
    index: int
    name: str
    kind: str
    span: float
    depth: float
    thickness: float
    swapped: bool = False

    @property
    def key(self):
        return f"R{self.row}-{self.index}"

    def turn(self):
        return Cut(
            self.row,
            self.index,
            self.name,
            self.kind,
            self.depth,
            self.span,
            self.thickness,
            not self.swapped,
        )

    def poses(self):
        return (self, self.turn()) if self.span != self.depth else (self,)


@dataclass(frozen=True)
class Case:
    frame: str
    code: str
    left: Cut
    right: Cut
    top: Cut
    bottom: Cut
    others: tuple[Cut, ...]
    skipped: tuple[int, ...]
    pending: tuple[int, ...]
    note: str = ""

    @property
    def core(self):
        return self.left, self.right, self.top, self.bottom

    @property
    def rows(self):
        return tuple(sorted({cut.row for cut in (*self.core, *self.others)} | set(self.skipped)))

    @property
    def label(self):
        return (
            " · ".join(" ".join(v.split()) for v in (self.frame, self.code) if v.strip())
            or f"报价行 {self.left.row}"
        )

    @classmethod
    def restore(cls, row):
        return cls(
            row["frame"],
            row["code"],
            *(Cut(**row[name]) for name in ("left", "right", "top", "bottom")),
            tuple(Cut(**item) for item in row["others"]),
            tuple(row["skipped"]),
            tuple(row["pending"]),
            row["note"],
        )


def _side(name):
    if ("左" in name and "右" in name) or "左右" in name:
        return ""
    if "左" in name or re.search(r"\bleft\b", name, re.I):
        return "L"
    if "右" in name or re.search(r"\bright\b", name, re.I):
        return "R"
    return ""


def _role(name):
    if SKIP.search(name):
        return "other"
    if "顶底板" in name or "上下板" in name or "顶底盖板" in name:
        return "pair"
    if "下面顶板" in name or "层顶板" in name:
        return "other"
    return infer_role(name)


def _valid(cut: Line):
    a, b, t = cut.size
    return (
        all(v is not None and 0 < v <= 20000 for v in cut.size)
        and 2 <= t <= 100
        and min(a, b) >= max(60, t * 2)
        and cut.pieces
        and 0 < cut.pieces <= MAX_PER_CASE
        and float(cut.pieces).is_integer()
    )


def _orient(left, right, top, bottom):
    """测试每块板面对调长宽后的 16 种情况，优先保持共用深度，平局时保留原方向。"""

    def score(poses):
        a, b, t, d = poses
        thickness = a.thickness + b.thickness
        diff = abs(t.span - d.span)
        gap = min(diff, abs(diff - thickness))
        widths = [x.depth for x in poses]
        return (
            abs(a.span - b.span) * 3
            + abs(a.depth - b.depth) * 2
            + gap * 2
            + max(widths)
            - min(widths)
            + abs(t.depth - d.depth),
            sum(x.swapped for x in poses),
        )

    return min(product(*(x.poses() for x in (left, right, top, bottom))), key=score)


def _candidate(frame, code, entries, note=""):
    if not 1 <= len(entries) <= MAX_PER_CASE:
        return None
    parts = defaultdict(list)
    skipped = []
    pending = []
    count = 0
    for row, line in entries:
        if line.action == "排除":
            continue
        name = " ".join(line.name.split())[:180]
        role = _role(name)
        if not _valid(line) or role not in (
            "side",
            "top",
            "bottom",
            "back",
            "divider",
            "shelf",
            "door",
            "pair",
        ):
            skipped.append(row)
            continue
        pieces = int(line.pieces)
        count += pieces
        if count > MAX_PER_CASE:
            return None
        if line.action != "计入":
            pending.append(row)
        if role == "pair" and pieces != 2:
            return None
        for j in range(1, pieces + 1):
            kind = ("top" if j == 1 else "bottom") if role == "pair" else role
            parts[kind].append(Cut(row, j, name, kind, *line.size))
    if len(parts["side"]) != 2 or len(parts["top"]) != 1 or len(parts["bottom"]) != 1:
        return None
    left, right = parts["side"]
    sides = _side(left.name), _side(right.name)
    if sides[0] and sides[0] == sides[1]:
        return None
    if sides[0] == "R" or sides[1] == "L":
        left, right = right, left
    core = _orient(left, right, parts["top"][0], parts["bottom"][0])
    other = tuple(cut for kind in ("divider", "shelf", "back", "door") for cut in parts[kind])
    return Case(frame[:80], code[:80], *core, other, tuple(skipped), tuple(pending), note)


def cases(lines: list[Line], start: int = 10) -> list[Case]:
    """优先图框与编号双重归组。单个柜号内如果每块板编号不同，允许同框回退。"""
    frames = defaultdict(lambda: defaultdict(list))
    for row, line in enumerate(lines, start):
        ref = line.source
        frame = (
            ref.get("客户姓名", ""),
            ref.get("布局", ""),
            ref.get("下单日期", ""),
            ref.get("工作表", ""),
            ref.get("图框Handle", ""),
            line.frame,
        )
        frames[frame][line.code].append((row, line))

    result = []
    for frame, by_code in frames.items():
        found = []
        for code, entries in by_code.items():
            if item := _candidate(frame[-1], code, entries):
                found.append(item)
        if not found and frame[-1] and 1 < len(by_code) <= MAX_PER_CASE:
            combined = sorted((row, line) for group in by_code.values() for row, line in group)
            if item := _candidate(
                frame[-1], "", combined, "同一柜号或图框下的板件编号不同，请确认属于同一柜箱。"
            ):
                found.append(item)
        result.extend(found)
    return result
