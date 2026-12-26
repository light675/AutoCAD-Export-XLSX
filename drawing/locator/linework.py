# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""轻量的 DXF 平面轮廓底图。有限制地读取本地块，忽略样式、外部图形及填充。"""

from __future__ import annotations

import math
from itertools import islice

from ezdxf.math import Matrix44

from dxf_reader import MAX_BLOCK_DEPTH, is_xref_name

MAX_NODES = 140_000
MAX_POINTS = 210_000
EVEN_CURVES = 48


def _circle(entity, kind):
    if kind == "CIRCLE":
        steps = EVEN_CURVES
        start = 0
        span = 360
    else:
        start = float(entity.dxf.start_angle)
        span = (float(entity.dxf.end_angle) - start) % 360 or 360
        steps = max(3, math.ceil(EVEN_CURVES * span / 360))
    return entity.vertices(start + span * i / steps for i in range(steps + 1))


def _paths(entity, kind):
    if kind == "LINE":
        yield (entity.dxf.start, entity.dxf.end)
    elif kind in {"CIRCLE", "ARC"}:
        yield _circle(entity, kind)
    elif kind in {"POLYLINE", "LWPOLYLINE"}:
        if kind == "POLYLINE" and not entity.is_2d_polyline:
            return
        if len(entity) > 10_000:
            return
        if entity.has_arc:
            for sub in entity.virtual_entities():
                yield from _paths(sub, sub.dxftype())
        else:
            path = list(entity.vertices_in_wcs() if kind == "LWPOLYLINE" else entity.points_in_wcs())
            if path and entity.is_closed:
                path.append(path[0])
            yield path


class Linework:
    """展开本地块的预算按整份文件限制。首先保留本布局顶层几何，再绘制块内背景线。"""

    def __init__(self, *, max_points=MAX_POINTS, max_nodes=MAX_NODES):
        self.available = max_points
        self.nodes = max_nodes
        self.incomplete = False

    def read(self, layout, scale):
        paths = []
        queued = []
        transform = Matrix44.scale(scale)

        def visit(entities, matrix, ancestors=()):
            for entity in entities:
                if self.available <= 0 or self.nodes <= 0:
                    self.incomplete = True
                    return
                self.nodes -= 1
                kind = entity.dxftype()
                if kind not in {"INSERT", "LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE"}:
                    continue
                try:
                    if entity.dxf.get("invisible", 0) or is_xref_name(entity.dxf.layer):
                        continue
                    if kind == "INSERT":
                        if len(ancestors) >= MAX_BLOCK_DEPTH or entity.dxf.name in ancestors:
                            self.incomplete = True
                            continue
                        if is_xref_name(entity.dxf.name):
                            continue
                        block = entity.block()
                        if not block or block.block.is_xref:
                            continue
                        if entity.mcount > 256:
                            self.incomplete = True
                        instances = entity.multi_insert() if entity.mcount > 1 else [entity]
                        for ins in islice(instances, 256):
                            if len(queued) > 20_000:
                                self.incomplete = True
                                break
                            queued.append((block, ins.matrix44() @ matrix, (*ancestors, ins.dxf.name)))
                        continue
                    for path in _paths(entity, kind):
                        pts = []
                        for p in matrix.transform_vertices(path):
                            if not (abs(p.x) < 1e12 and abs(p.y) < 1e12):
                                pts = []
                                break
                            pts.append((round(p.x, 3), round(p.y, 3)))
                        if len(pts) < 2:
                            continue
                        if len(pts) > self.available:
                            self.incomplete = True
                            self.available = 0
                            return
                        self.available -= len(pts)
                        paths.append(pts)
                except (ArithmeticError, LookupError, AttributeError, TypeError, ValueError):
                    self.incomplete = True

        visit(layout, transform)
        # 遍历迭代中追加的嵌套实例，不递归使用 Python 调用栈。
        for block, matrix, ancestors in queued:
            if self.available <= 0 or self.nodes <= 0:
                self.incomplete = True
                break
            visit(block, matrix, ancestors)
        return paths
