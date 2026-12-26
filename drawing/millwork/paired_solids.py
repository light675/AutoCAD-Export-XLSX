# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把 03 核验工作簿中的两组三维实测记录恢复为可并排查看的长方体板件。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from drawing.cabinet.model import MAX_PANELS, ROLES, Panel

from .inspection import TOLERANCE
from .results import CheckBook, Section
from .solids import Model, Solid, _at_positions, _different

HEADS = (
    "板号",
    "柜号",
    "用途",
    "实体句柄",
    "中心 X",
    "中心 Y",
    "中心 Z",
    "X 跨度",
    "Y 跨度",
    "Z 跨度",
    "铰链侧",
)
ROLE = {v: k for k, v in ROLES.items() if k != "auto"}
HINGE = {"": "-", "左": "left", "右": "right"}


def _extract(page: Section | None) -> Model:
    output = Model()
    if page is None:
        return output
    if page.heads != HEADS or len(page.entries) > MAX_PANELS:
        raise ValueError("三维记录表头不符或实体过多。")
    seen = set()
    for r in page.entries:
        code, cabinet, role, handle, *numbers, hinge = r.cells
        try:
            if not r.code or not re.fullmatch("[0-9A-F]{1,16}", handle) or handle in seen:
                raise ValueError
            if not re.fullmatch("[A-Z][A-Z0-9_-]{0,14}", cabinet):
                raise ValueError
            if (ROLE[role] == "door") != bool(hinge):
                raise ValueError
            seen.add(handle)
            center = tuple(map(float, numbers[:3]))
            size = tuple(map(float, numbers[3:]))
            part = Solid(handle, cabinet, code, ROLE[role], HINGE[hinge], center, size)
            panel(part)  # 复用模型的范围及有限数值检查。
            output.solids.append(part)
        except (KeyError, ValueError, OverflowError) as exc:
            raise ValueError(f"{page.title} 第 {r.source_row} 行的板号、句柄、类别或几何数据无效。") from exc
    return output


def panel(part: Solid) -> Panel:
    """同一板号可有多件，三维点击选中的是独立实体句柄。"""
    return Panel(
        part.handle,
        ROLES[part.role],
        part.center,
        part.size,
        group=part.cabinet,
        role=part.role,
        hinge="" if part.hinge == "-" else part.hinge,
    )


@dataclass(frozen=True)
class Instance:
    left: Solid | None
    right: Solid | None

    @property
    def code(self):
        return (self.left or self.right).code

    @property
    def owner(self):
        return (self.left or self.right).cabinet

    @property
    def differences(self):
        a, b = self.left, self.right
        if not a or not b:
            return ("DXF 缺件" if not a else "DWG 缺件",)
        return tuple(
            k
            for k, flag in (
                ("归属", a.cabinet != b.cabinet or a.role != b.role),
                ("位置", _different(a.center, b.center, TOLERANCE)),
                ("尺寸", _different(a.size, b.size, TOLERANCE)),
                ("铰链", a.hinge != b.hinge),
            )
            if flag
        )


def compare_solids(book: CheckBook) -> list[Instance]:
    """先配对同号同位置的件，保留每一个未匹配实体。图内两套证据均来自核验时的记录。"""
    old, new = [_extract(book.sections.get(side + " 三维")).groups() for side in ("DXF", "DWG")]
    rows = []
    for code in sorted(old.keys() | new.keys()):
        before, after = old[code], new[code]
        pairs = list(_at_positions(before, after, TOLERANCE))
        rows.extend(Instance(a, b) for a, b in pairs)
        used_a = {a.handle for a, _ in pairs}
        used_b = {b.handle for _, b in pairs}
        rows.extend(Instance(a, None) for a in before if a.handle not in used_a)
        rows.extend(Instance(None, b) for b in after if b.handle not in used_b)
    if not rows:
        raise ValueError("这份核验表没有可比对的三维柜体实体。")
    return sorted(rows, key=lambda r: (not r.differences, r.code, (r.left or r.right).center))
