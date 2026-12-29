# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在本机生成受限大小的几何预览。忽略外部引用和光栅，不读取图中指定的文件。"""

from __future__ import annotations

import base64
import io
import os
from collections import Counter
from functools import lru_cache
from math import isfinite
from pathlib import Path

from ezdxf.math import Vec2
from PIL import Image, ImageDraw, ImageFont

from .operations import point
from .service import load

PALETTE = {
    1: "#e56860",
    2: "#e5ba69",
    3: "#64c49e",
    4: "#75c9dc",
    5: "#76a4ea",
    6: "#e0a4e5",
    7: "#e4ecf7",
    8: "#aabbd2",
    30: "#dfb075",
    42: "#f2cb7f",
    94: "#79d7a4",
    151: "#74bdea",
}


@lru_cache(maxsize=64)
def _font(size):
    for path in (
        Path(os.getenv("SystemRoot", "C:/Windows")) / "Fonts" / "msyh.ttc",
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ):
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _paths(doc):
    shapes, skipped, visited = [], Counter(), 0
    vertices = 0

    def add(coords, color, text="", height=0):
        nonlocal vertices
        pts = [Vec2(p) for p in coords]
        vertices += len(pts)
        if vertices > 180000:
            raise ValueError("预览线段过多，请按区域拆图。")
        if pts and all(isfinite(v) and abs(v) <= 1e8 for p in pts for v in p):
            shapes.append((pts, color, text, height))

    def visit(e, depth=0):
        nonlocal visited
        visited += 1
        if visited > 30000:
            raise ValueError("预览对象过多，请按区域拆图。")
        kind = e.dxftype()
        layer = e.dxf.get("layer", "0")
        if layer not in doc.layers or e.dxf.get("invisible", 0):
            skipped[kind] += 1
            return
        entry = doc.layers.get(layer)
        if entry.is_off() or entry.is_frozen():
            skipped[kind] += 1
            return
        index = e.dxf.get("color", 256)
        color = PALETTE.get(entry.color if index == 256 else index, "#b8cce5")
        if kind == "LINE":
            add((e.dxf.start, e.dxf.end), color)
        elif kind == "LWPOLYLINE" and not e.has_arc:
            if len(e) > 20000:
                raise ValueError("折线点数过多。")
            pts = list(e.vertices_in_wcs())
            add(pts + (pts[:1] if e.closed else []), color)
        elif kind in ("CIRCLE", "ARC"):
            a, b = (e.dxf.start_angle, e.dxf.end_angle) if kind == "ARC" else (0, 360)
            add(e.vertices([a + ((b - a) % 360 or 360) * i / 96 for i in range(97)]), color)
        elif kind in ("TEXT", "MTEXT"):
            raw = e.plain_text()[:100]
            location = e.dxf.insert
            if kind == "TEXT":
                location = e.get_placement()[1]
            add([location], color, raw, e.dxf.height if kind == "TEXT" else e.dxf.char_height)
        elif kind == "SOLID":
            add(e.wcs_vertices(close=True), color)
        elif kind in ("DIMENSION", "INSERT", "LWPOLYLINE", "POLYLINE") and depth < 5:
            if kind == "INSERT":
                block = e.block()
                if block is None or block.block.is_xref or e.mcount != 1:
                    skipped[kind] += 1
                    return
            for child in e.virtual_entities():
                visit(child, depth + 1)
        elif kind == "HATCH":
            for path in e.paths:
                if not hasattr(path, "vertices") or len(path.vertices) > 10000:
                    skipped[kind] += 1
                    continue
                pts = [(p[0], p[1]) for p in path.vertices]
                add(pts + pts[:1], color)
        else:
            skipped[kind] += 1

    for entity in doc.modelspace():
        try:
            visit(entity)
        except (ArithmeticError, AttributeError, TypeError, IndexError, KeyError):
            skipped[entity.dxftype()] += 1
    if not shapes:
        raise ValueError("没有可预览的模型空间二维图元。")
    return shapes, skipped


def preview(path, digest="", *, box=None, width=960):
    if type(width) is not int or not 320 <= width <= 1400:
        raise ValueError("预览宽度为 320 至 1400 像素。")
    doc, digest, recovered = load(path, digest)
    shapes, skipped = _paths(doc)
    if box is not None:
        if not isinstance(box, list) or len(box) != 4:
            raise ValueError("请提供 [左,下,右,上] 查看范围。")
        (x, y), (right, top) = point(box[:2]), point(box[2:])
        if min(right - x, top - y) < 0.01:
            raise ValueError("查看范围无效。")
    else:
        all_points = [p for pts, *_ in shapes for p in pts]
        x, y = min(p.x for p in all_points), min(p.y for p in all_points)
        right, top = max(p.x for p in all_points), max(p.y for p in all_points)
    height = round(width * 0.64)
    scale = min((width - 40) / max(1, right - x), (height - 40) / max(1, top - y))
    image = Image.new("RGB", (width, height), "#142131")
    draw = ImageDraw.Draw(image)
    for pts, color, text, size in shapes:
        xy = [
            (
                max(-1e7, min(1e7, width / 2 + (p.x - (x + right) / 2) * scale)),
                max(-1e7, min(1e7, height / 2 - (p.y - (y + top) / 2) * scale)),
            )
            for p in pts
        ]
        if text:
            if size * scale >= 2 and -500 < xy[0][0] < width and -60 < xy[0][1] < height + 60:
                draw.text(
                    xy[0], text, fill=color, font=_font(max(6, min(46, round(size * scale)))), anchor="ls"
                )
        elif len(xy) > 1:
            draw.line(xy, fill=color, width=1)
    buffer = io.BytesIO()
    image.quantize(64).save(buffer, "PNG", optimize=True)
    if buffer.tell() > 170 * 1024:
        raise ValueError("图像过大，请降低预览宽度或缩小范围。")
    return {
        "source_sha256": digest,
        "insunits": doc.units,
        "box": [x, y, right, top],
        "recovered": recovered,
        "width": width,
        "height": height,
        "mime": "image/png",
        "data": base64.b64encode(buffer.getvalue()).decode("ascii"),
        "skipped": dict(skipped.most_common(40)),
        "scope": "模型空间俯视示意，填充仅画轮廓，文字按水平显示。三维、外部引用及未支持对象不在预览内。尺寸以实测为准。",
    }
