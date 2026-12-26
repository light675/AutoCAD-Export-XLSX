# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可解释的参数柜。只有用户选定的外廓与假设用于推演，不把二维尺寸当作实际板位。"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from quote_data import number

from .math3d import ZERO, vector
from .model import DEFAULT_GROUP, Assembly, Bounds, Panel


@dataclass(frozen=True)
class Design:
    width: float = 900.0
    depth: float = 560.0
    height: float = 2000.0
    thickness: float = 18.0
    back: float = 9.0
    shelves: int = 3
    dividers: int = 0
    doors: int = 2
    gap: float = 2.0
    group: str = DEFAULT_GROUP

    def validate(self):
        for v in (self.width, self.depth, self.height, self.thickness, self.gap, self.back):
            if type(v) not in (int, float) or not math.isfinite(v) or v < 0 or v > 100000:
                raise ValueError("柜体尺寸应为 0 至 100000 mm 的有限数字。")
        vector((self.width, self.depth, self.height), "宽、深、高", positive=True)
        if self.thickness <= 0:
            raise ValueError("板厚必须大于 0。")
        for value, name, limit in (
            (self.shelves, "层板数", 30),
            (self.dividers, "竖隔板数", 20),
            (self.doors, "门数", 24),
        ):
            if type(value) is not int or not 0 <= value <= limit:
                raise ValueError(f"{name}应为 0 至 {limit} 的整数。")
        if (
            self.width <= (self.dividers + 2) * self.thickness
            or self.height <= (self.shelves + 2) * self.thickness
        ):
            raise ValueError("可用空间放不下这些板件。请减少层板、隔板数量或增大柜体。")
        if self.body_depth <= 0:
            raise ValueError("柜深不足以容纳门板和背板。")
        if self.doors and (self.width <= (self.doors + 1) * self.gap or self.height <= 2 * self.gap):
            raise ValueError("门缝占满了可用宽度或高度。")

    @property
    def front(self):
        return self.thickness + self.gap if self.doors else 0

    @property
    def body_depth(self):
        return self.depth - self.front - self.back


def build(design: Design, *, source="参数推演") -> Assembly:
    design.validate()
    w, d, h = design.width, design.depth, design.height
    t = design.thickness
    y, depth = design.front, design.body_depth
    panels = []

    def append(name, low, size, role, hinge=""):
        code = f"P{len(panels) + 1:03d}"
        panels.append(
            Panel.from_min(code, name, low, size, role=role, group=design.group, hinge=hinge, source=source)
        )

    append("左侧板", (0, y, 0), (t, depth, h), "side")
    append("右侧板", (w - t, y, 0), (t, depth, h), "side")
    append("底板", (t, y, 0), (w - 2 * t, depth, t), "bottom")
    append("顶板", (t, y, h - t), (w - 2 * t, depth, t), "top")
    if design.back:
        append("背板", (0, d - design.back, 0), (w, design.back, h), "back")
    sections = design.dividers + 1
    inner = (w - (sections + 1) * t) / sections
    clear = (h - (design.shelves + 2) * t) / (design.shelves + 1)
    for n in range(sections):
        x = t + n * (inner + t)
        if n:
            append(f"竖隔板 {n}", (x - t, y, t), (t, depth, h - 2 * t), "divider")
        for k in range(1, design.shelves + 1):
            append(f"第 {n + 1} 格层板 {k}", (x, y, k * (clear + t)), (inner, depth, t), "shelf")
    if design.doors:
        gap = design.gap
        width = (w - gap * (design.doors + 1)) / design.doors
        for j in range(design.doors):
            append(
                f"门板 {j + 1}",
                (gap + j * (width + gap), 0, gap),
                (width, t, h - 2 * gap),
                "door",
                "left" if j % 2 == 0 else "right",
            )

    result = Assembly(panels, {design.group: Bounds(ZERO, (w, d, h))}, source, inferred=True)
    result.notes.append(
        "按侧板包顶底、外贴背板、等距分格和全盖门建立，外廓含门、背及门缝。未模拟开槽与五金。"
    )
    result.validate()
    return result


@dataclass(frozen=True)
class Outline:
    code: str
    name: str
    raw_dims: tuple[float, float, float]
    order: str
    source: str

    def dimensions(self, order=None):
        labels = order or self.order
        if len(labels) != 3 or set(labels) != set("WDH"):
            raise ValueError("请明确三项尺寸分别对应柜宽、柜深和柜高。")
        dims = dict(zip(labels, self.raw_dims))
        return dims["W"], dims["D"], dims["H"]


def suggested_order(text: str, dims) -> str:
    """优先保留 W/D/H 或宽深高标签。无标记时仅给出可手工调整的初值。"""
    tokens = re.findall(r"(?:^|[^a-zA-Z])([WwDdHh宽深高])\s*[:：=]?\s*(?=\d)", text)
    labels = "".join({"宽": "W", "深": "D", "高": "H"}.get(k, k.upper()) for k in tokens)
    if len(labels) == 3 and set(labels) == set("WDH"):
        return labels
    if re.search(r"衣柜|高柜|书柜|储物柜|酒柜", text):
        height = max(range(3), key=lambda i: dims[i])
        depth = min((i for i in range(3) if i != height), key=lambda i: dims[i])
    else:
        depth = min(range(3), key=lambda i: dims[i])
        height = max(i for i in range(3) if i != depth)
    return "".join("D" if i == depth else "H" if i == height else "W" for i in range(3))


def outlines(rows: list[dict]) -> list[Outline]:
    proposals = []
    for i, row in enumerate(rows, 1):
        name = str(row.get("部件名称", ""))
        dims = tuple(number(row.get(k), dim=True) for k in ("长(mm)", "宽(mm)", "厚(mm)"))
        if not all(x is not None and 80 <= x <= 20000 for x in dims):
            continue
        if "柜" not in name and row.get("类别") != "疑似整柜外廓":
            continue
        if any(w in name for w in ("冰箱", "洗衣机", "空调", "洗碗机", "烤箱", "设备", "开孔")):
            continue
        raw = str(row.get("原始行", ""))
        source = str(row.get("图框ID") or f"明细 {i}")
        code = str(row.get("部件编号", ""))
        proposals.append(Outline(code, name, dims, suggested_order(name + " " + raw, dims), source))
    return proposals
