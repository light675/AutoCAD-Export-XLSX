# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""检查实际三维柜体，验证 ACIS 方板、件数、用途、位置与铰链方向。"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from drawing.cabinet.dxf import _millwork, _solid_meshes
from drawing.cabinet.mesh import cuboid
from drawing.cabinet.model import MAX_PANELS

if TYPE_CHECKING:
    from .inspection import Reading


@dataclass(frozen=True)
class Solid:
    handle: str
    cabinet: str
    code: str
    role: str
    hinge: str
    center: tuple[float, float, float]
    size: tuple[float, float, float]

    @property
    def cut(self):
        """按柜体板件的实际摆放取长宽厚，不把长边和短边任意交换。"""
        x, y, z = self.size
        if self.role in ("side", "divider"):
            return z, y, x
        if self.role in ("door", "back"):
            return z, x, y
        return x, y, z


@dataclass
class Model:
    solids: list[Solid] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    owners: dict[str, str] = field(default_factory=dict)

    def groups(self):
        by_code = defaultdict(list)
        for s in self.solids:
            by_code[s.code].append(s)
        for group in by_code.values():
            group.sort(key=lambda obj: (*obj.center, obj.handle))
        return by_code


def _round(v):
    return tuple(round(x, 6) or 0.0 for x in v)


def _solid(ent):
    tags = _millwork(ent)
    if (
        len(tags) != 5
        or tags[0] != "ASSEMBLY"
        or tags[3] not in {"side", "divider", "shelf", "top", "bottom", "back", "door"}
    ):
        raise ValueError("缺少柜体或板件身份")
    _, cabinet, code, role, hinge = tags
    if (role == "door") != (hinge in {"left", "right"}):
        raise ValueError("铰链方向与板件用途不符")
    meshes = iter(_solid_meshes(ent))
    faces = list(next(meshes, []))
    if not faces or next(meshes, None) is not None:
        raise ValueError("每件须为单一实体")
    panel = cuboid(faces, code, role)
    if any(abs(angle) > 1e-5 for angle in panel.rotation):
        raise ValueError("整套交付图的柜板须与三轴平行")
    return Solid(ent.dxf.handle, cabinet, code, role, hinge, _round(panel.center), _round(panel.size))


def read_solids(doc) -> Model:
    model = Model()
    if doc.units != 4:
        model.errors.append("三维图纸单位不是毫米。")
    for ent in doc.modelspace():
        layer = ent.dxf.get("layer", "")
        kind = ent.dxftype()
        if layer != "AX-3D" and kind not in ("3DSOLID", "BODY"):
            continue
        if len(model.errors) + len(model.solids) >= MAX_PANELS:
            raise ValueError("三维核验对象过多，请分批出图。")
        if kind != "3DSOLID" or layer != "AX-3D":
            model.errors.append(f"对象 {ent.dxf.handle} 的装配图层或类型有变化，请复核。")
            continue
        try:
            model.solids.append(_solid(ent))
        except MemoryError:
            raise
        except Exception as exc:
            # 不受支持的 ACIS 数据不按包围盒冒充真实尺寸，保留对象定位。
            detail = str(exc) if isinstance(exc, ValueError) and len(str(exc)) < 90 else "无法解析 ACIS 方板"
            model.errors.append(f"三维对象 {ent.dxf.handle} 未核验。{detail}。")
    model.solids.sort(key=lambda s: (s.code, s.center, s.handle))
    return model


def expect_owner(entity):
    """由下料行保留该件是否必须出现在柜体中，可发现两份图同时漏画了整组实体。"""
    if not entity.has_xdata("AX_WOOD_1"):
        return ""
    values = [t.value for t in entity.get_xdata("AX_WOOD_1") if t.code == 1000]
    if len(values) == 2 and values[0] == "CABINET" and re.fullmatch(r"[A-Z][A-Z0-9_-]{0,14}", values[1]):
        return values[1]
    raise ValueError("板件归属标记异常。")


def _different(a, b, tol):
    return any(abs(x - y) > tol + 1e-8 for x, y in zip(a, b, strict=True))


def _at_positions(aa, bb, tolerance):
    """先锁定位置未变的板件，避免少一扇门时误报其余门扇位置和铰链全部变化。"""
    pool = defaultdict(list)
    for b in reversed(bb):
        pool[b.center].append(b)
    remaining = []
    for a in aa:
        if pool[a.center]:
            yield a, pool[a.center].pop()
        else:
            remaining.append(a)
    candidates = [s for group in pool.values() for s in group]
    displaced = []
    for a in remaining:
        match = next(
            (i for i, s in enumerate(candidates) if not _different(a.center, s.center, tolerance)), None
        )
        if match is None:
            displaced.append(a)
        else:
            yield a, candidates.pop(match)
    yield from zip(displaced, candidates)


def check_solid_pair(left: Reading, right: Reading, tolerance):
    """按编号配对同规格柜件，同一柜件的层板、门扇还要按中心位置逐件对应。"""
    if left.model is None or right.model is None:
        return {}
    old, new = left.model.groups(), right.model.groups()
    parts = [{p.code: p for p in r.parts} for r in (left, right)]
    changes = {}
    for code in sorted(set(old) | set(new) | left.model.owners.keys()):
        aa, bb = old[code], new[code]
        owner = left.model.owners.get(code)
        flags = []
        if (
            not aa
            or len(aa) != len(bb)
            or any(not p.get(code) or p[code].quantity != len(g) for p, g in zip(parts, (aa, bb)))
        ):
            flags.append("三维件数")
        if any(owner and obj.cabinet != owner for obj in (*aa, *bb)):
            flags.append("柜号")
        for group, source in zip((aa, bb), parts):
            if code in source and any(_different(s.cut, source[code].size, tolerance) for s in group):
                flags.append("实体与下料尺寸")
        for a, b in _at_positions(aa, bb, tolerance):
            if a.cabinet != b.cabinet or a.role != b.role:
                flags.append("三维归属")
            if a.hinge != b.hinge:
                flags.append("铰链方向")
            if _different(a.size, b.size, tolerance):
                flags.append("三维尺寸")
            if _different(a.center, b.center, tolerance):
                flags.append("三维位置")
        if flags:
            changes[code] = tuple(dict.fromkeys(flags))
    return changes
