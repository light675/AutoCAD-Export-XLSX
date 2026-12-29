# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""有限的二维操作集。只接收结构化参数，不解释命令、路径或脚本。"""

from __future__ import annotations

import math
import re

from ezdxf.math import Matrix44, Vec2

# 必填参数与可选参数同时用来生成对模型公开的操作说明。
CREATE = {
    "line": ("start end", ""),
    "rectangle": ("start end", ""),
    "polyline": ("points", "closed"),
    "circle": ("center radius", ""),
    "arc": ("center radius start_angle end_angle", ""),
    "hatch": ("points", ""),
    "text": ("at text height", ""),
    "dimension": ("start end base", ""),
}
EDIT = {
    "move": ("target delta", ""),
    "copy": ("target delta", ""),
    "mirror": ("target axis position", ""),
    "offset": ("target distance", ""),
    "trim": ("target start end", ""),
    "delete": ("target", ""),
}
LAYER = re.compile(r"[\w\u3400-\u9fff -]{1,48}")
MAX_OPS = 256
MAX_COORD = 1_000_000
EDITABLE = {"LINE", "LWPOLYLINE", "CIRCLE", "ARC", "TEXT"}
DEFAULTS = {"dimension": "AI-尺寸", "text": "AI-说明", "hatch": "AI-填充"}


def guide():
    return {
        "unit": "mm",
        "plane": "模型空间 XY，坐标 [x,y]，角度为逆时针度数",
        "max_actions": MAX_OPS,
        "coordinate_limit": MAX_COORD,
        "create": {
            op: {"required": a.split(), "optional": [*b.split(), "layer", "id"]}
            for op, (a, b) in CREATE.items()
        },
        "edit": {
            op: {"required": a.split(), "optional": [] if op == "delete" else ["id"]}
            for op, (a, _) in EDIT.items()
        },
        "usage": "每项含 op。target 用模型空间十六进制句柄或本批 $id。mirror 复制到 x 或 y 等于 position 的镜像侧。"
        "offset 平行复制直线，正数向左。trim 取原线段的子段。dimension 为水平或垂直的真实线性标注。"
        "修改仅作用于新副本。不能直接修改 AX 业务图元、隐藏或锁定的图层。",
        "example": [
            {"op": "rectangle", "start": [0, 0], "end": [800, 600], "id": "frame"},
            {"op": "dimension", "start": [0, 0], "end": [800, 0], "base": [0, -60]},
            {"op": "copy", "target": "$frame", "delta": [950, 0]},
        ],
    }


def number(value, *, positive=False):
    if type(value) not in (int, float) or not -MAX_COORD <= value <= MAX_COORD:
        raise ValueError("请使用绝对值不超过 100 万的有限数值。")
    if positive and value < 0.001:
        raise ValueError("半径或高度应至少为 0.001 mm。")
    return float(value)


def point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("请用 [x,y] 表示毫米坐标。")
    return Vec2(number(value[0]), number(value[1]))


def _ends(args):
    a, b = point(args["start"]), point(args["end"])
    if a.distance(b) < 0.001:
        raise ValueError("起点与终点过近。")
    return a, b


def _layer(doc, name):
    if (
        not isinstance(name, str)
        or not LAYER.fullmatch(name)
        or name != name.strip()
        or name.upper().startswith("AX-")
    ):
        raise ValueError("请使用常规图层名，AX- 图层由专业工具维护。")
    if name not in doc.layers:
        doc.layers.add(name, color={"AI-尺寸": 4, "AI-说明": 7, "AI-填充": 8}.get(name, 3))
    layer = doc.layers.get(name)
    if layer.is_locked() or layer.is_off() or layer.is_frozen():
        raise ValueError("图层不可见或已锁定。")
    return name


def _vertices(args):
    raw = args["points"]
    closed = args.get("closed", args["op"] == "hatch")
    if type(closed) is not bool or not isinstance(raw, list) or not (3 if closed else 2) <= len(raw) <= 256:
        raise ValueError("请提供 2 至 256 个顶点，闭合轮廓至少 3 点。")
    pts = [point(v) for v in raw]
    if len(set(pts)) != len(pts):
        raise ValueError("请去掉重复点，使用 closed 闭合。")
    if closed:
        from ezdxf.math import area, intersect_polylines_2d

        ring = [*pts, pts[0]]
        if area(ring) < 1e-6:
            raise ValueError("闭合区域面积过小。")
        for i, (a, b) in enumerate(zip(ring, ring[1:])):
            if a.distance(b) < 0.001:
                raise ValueError("轮廓边过短。")
            for j in range(i + 2, len(pts) - (i == 0)):
                c, d = ring[j : j + 2]
                if intersect_polylines_2d([a, b], [c, d]):
                    raise ValueError("轮廓自相交。")
    return pts, closed


def _draw(doc, args):
    op = args["op"]
    m = doc.modelspace()
    layer = _layer(doc, args.get("layer", DEFAULTS.get(op, "AI-草图")))
    attrs = {"layer": layer}
    if op in ("line", "rectangle", "dimension"):
        a, b = _ends(args)
        if op == "line":
            return m.add_line(a, b, dxfattribs=attrs)
        if op == "rectangle":
            if min(abs(a.x - b.x), abs(a.y - b.y)) < 0.001:
                raise ValueError("矩形需要两个对角点。")
            return m.add_lwpolyline([a, (b.x, a.y), b, (a.x, b.y)], close=True, dxfattribs=attrs)
        if a.x != b.x and a.y != b.y:
            raise ValueError("线性标注请给出水平或竖直的两点。")
        base = point(args["base"])
        if (a.x == b.x and base.x == a.x) or (a.y == b.y and base.y == a.y):
            raise ValueError("标注线与测量线重合。")
        size = min(32, max(0.1, a.distance(b) / 35))
        dim = m.add_linear_dim(
            base=base,
            p1=a,
            p2=b,
            angle=90 if a.x == b.x else 0,
            dxfattribs=attrs,
            dimstyle="Standard",
            override={
                "dimtxt": size,
                "dimasz": size * 0.75,
                "dimdec": 3,
                "dimzin": 8,
                "dimlfac": 1.0,
                "dimgap": size * 0.4,
                "dimexo": size * 0.4,
                "dimexe": size,
                "dimtad": 1,
            },
        )
        dim.render()
        return dim.dimension
    if op in ("hatch", "polyline"):
        pts, closed = _vertices(args)
        if op == "polyline":
            return m.add_lwpolyline(pts, close=closed, dxfattribs=attrs)
        fill = m.add_hatch(color=256, dxfattribs=attrs)
        fill.paths.add_polyline_path(pts, is_closed=True)
        return fill
    if op in ("circle", "arc"):
        center = point(args["center"])
        radius = number(args["radius"], positive=True)
        if op == "circle":
            return m.add_circle(center, radius, dxfattribs=attrs)
        start, end = (number(args[k]) % 360 for k in ("start_angle", "end_angle"))
        if math.isclose(start, end, abs_tol=1e-8):
            raise ValueError("圆弧需指定不同的起止角。")
        return m.add_arc(center, radius, start, end, dxfattribs=attrs)
    text = args["text"]
    if (
        not isinstance(text, str)
        or not 1 <= len(text.strip()) <= 200
        or len(text) > 200
        or re.search(r"[\x00-\x1f\ud800-\udfff]|%<|>%|%%|\\[uU]\+", text)
    ):
        raise ValueError("请使用 1 至 200 字的单行纯文字。")
    if "AI-Sans" not in doc.styles:
        doc.styles.add("AI-Sans", font="msyh.ttc")
    return m.add_text(
        text, height=number(args["height"], positive=True), dxfattribs={**attrs, "style": "AI-Sans"}
    ).set_placement(point(args["at"]))


def _edit(doc, args, targets):
    ref = args["target"]
    entity = targets.get(ref) if isinstance(ref, str) else None
    if not entity or not entity.is_alive or entity.dxftype() not in EDITABLE:
        raise ValueError("找不到可编辑的线、折线、圆弧、圆或文字。")
    if entity.dxf.get("invisible", 0) or entity.dxf.layer not in doc.layers:
        raise ValueError("不能修改隐藏或未定义图层的图元。")
    _layer(doc, entity.dxf.layer)
    if entity.dxf.get("extrusion", (0, 0, 1)) != (0, 0, 1) or entity.dxf.get("thickness", 0):
        raise ValueError("不支持修改非二维图元。")
    if any(getattr(entity.dxf, k).z for k in ("start", "end", "insert", "center") if entity.dxf.hasattr(k)):
        raise ValueError("不支持修改非零标高的图元。")
    if entity.dxftype() == "LWPOLYLINE" and entity.dxf.elevation:
        raise ValueError("不支持修改非零标高的折线。")
    op, m = args["op"], doc.modelspace()
    if op == "delete":
        m.delete_entity(entity)
        return None
    if op in ("copy", "offset", "mirror"):
        entity = entity.copy()
        m.add_entity(entity)
    if op in ("move", "copy"):
        delta = point(args["delta"])
        if delta.magnitude < 0.001:
            raise ValueError("请输入实际移动距离。")
        entity.translate(delta.x, delta.y, 0)
    elif op == "mirror":
        if args["axis"] not in ("x", "y") or entity.dxftype() == "TEXT":
            raise ValueError("镜像轴请选择 x 或 y，文字请另行放置。")
        x_axis = args["axis"] == "x"
        distance = 2 * number(args["position"])
        shift = (distance, 0, 0) if x_axis else (0, distance, 0)
        entity.transform(Matrix44.scale(*((-1, 1, 1) if x_axis else (1, -1, 1))) @ Matrix44.translate(*shift))
    else:
        if entity.dxftype() != "LINE":
            raise ValueError("裁剪与偏移仅支持直线。")
        a, b = Vec2(entity.dxf.start), Vec2(entity.dxf.end)
        vector = b - a
        if vector.magnitude < 0.001:
            raise ValueError("无法编辑零长线。")
        if op == "trim":
            c, d = _ends(args)
            for pt in (c, d):
                if abs(vector.det(pt - a)) / vector.magnitude > 1e-6 or not 0 <= (pt - a).dot(
                    vector
                ) <= vector.dot(vector):
                    raise ValueError("裁剪点必须位于原线段上。")
            entity.dxf.start, entity.dxf.end = c, d
        else:
            distance = number(args["distance"])
            if abs(distance) < 0.001:
                raise ValueError("请输入非零偏移量。")
            delta = vector.orthogonal().normalize(distance)
            entity.translate(delta.x, delta.y, 0)
    return entity


def apply_operations(doc, operations):
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPS:
        raise ValueError(f"一批请提交 1 至 {MAX_OPS} 个操作。")
    targets = {e.dxf.handle: e for e in doc.modelspace()}
    changes = []
    for n, args in enumerate(operations, 1):
        try:
            if not isinstance(args, dict) or not isinstance(args.get("op"), str):
                raise ValueError("请填写 op。")
            op = args["op"]
            if op not in CREATE and op not in EDIT:
                raise ValueError("不支持的草图操作。")
            required, optional = (CREATE if op in CREATE else EDIT)[op]
            allowed = set((required + " " + optional).split()) | {"op"}
            if op != "delete":
                allowed.add("id")
            if op in CREATE:
                allowed.add("layer")
            if not set(required.split()) <= args.keys() <= allowed:
                raise ValueError(f"{op} 操作的字段与说明不符。")
            key = args.get("id", "")
            if "id" in args and (
                not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z]\w{0,31}", key) or "$" + key in targets
            ):
                raise ValueError("请使用本批唯一的简短 id。")
            entity = _draw(doc, args) if op in CREATE else _edit(doc, args, targets)
            if entity is not None:
                if key:
                    targets["$" + key] = entity
                targets[entity.dxf.handle] = entity
                handle = entity.dxf.handle
            else:
                handle = args["target"]
            changes.append({"index": n, "op": op, "handle": handle})
        except (ValueError, TypeError, ArithmeticError, KeyError) as exc:
            raise ValueError(f"第 {n} 项未执行。{exc}") from exc
    return changes
