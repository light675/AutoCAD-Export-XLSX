# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从模型和布局提取轻量数据。只展开含文字、属性或目标轮廓的本地图块。"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import ezdxf
from ezdxf import recover
from ezdxf.math import Matrix44
from ezdxf.tools.text import plain_mtext

from cutlist_parser import FORMULA_RE, normalize_text

FRAME_LAYER = "PH-图框内框"
PROCESS_LAYER = "PH-部件拆单"
FRAME_LAYERS = (FRAME_LAYER, "图框内框", "图框", "内图框", "拆单图框", "下料图框", "FRAME", "BORDER")
PROCESS_LAYERS = (PROCESS_LAYER, "部件拆单", "拆单部件", "板件轮廓", "下料板件", "PARTS")
MIN_FRAME_SIDE = 100.0
MIN_PART_SIDE = 10.0
MAX_BLOCK_DEPTH = 12
MAX_BLOCK_ENTITIES = 200_000
MM_SCALE = {"mm": 1, "cm": 10, "m": 1000, "in": 25.4}


@dataclass
class TextItem:
    x: float
    y: float
    height: float
    text: str
    is_mtext: bool
    handle: str
    layer: str = ""
    source: str = "文字"
    angle: float = 0.0
    alignment: int = 1


@dataclass
class PolyShape:
    layer: str
    pts: list[tuple[float, float]]
    bbox: tuple[float, float, float, float]  # min_x, min_y, max_x, max_y
    width: float  # 外接水平宽
    height: float  # 外接垂直高
    min_side: float  # 真实短边（4顶点四边形按边长计算）
    max_side: float  # 真实长边
    area: float
    handle: str
    # 把旋转或镜像的标题栏还原到阅读方向，不改变输出的原图位置。
    axes: tuple[float, float, float, float] | None = None

    @property
    def center(self) -> tuple[float, float]:
        return ((self.bbox[0] + self.bbox[2]) / 2.0, (self.bbox[1] + self.bbox[3]) / 2.0)


@dataclass
class BlockInfo:
    name: str
    layer: str
    attrs: dict[str, str]
    points: list[tuple[float, float]]
    handle: str
    height: float = 0.0


@dataclass
class NativeTable:
    layout: str
    anchor: TextItem
    rows: list[list[str]]


@dataclass
class Drawing:
    layout: str
    texts: list[TextItem] = field(default_factory=list)
    frames: list[PolyShape] = field(default_factory=list)
    parts: list[PolyShape] = field(default_factory=list)
    blocks: list[BlockInfo] = field(default_factory=list)
    native_tables: list[NativeTable] = field(default_factory=list)
    warnings: set[str] = field(default_factory=set)


def read_dxf_safely(path: Path):
    """兼容 UTF-8、GBK（AutoCAD 2004/2006）以及不规范 DXF 文件头的读取。"""
    if Path(path).suffix.lower() == ".dwg":
        from drawing.dwg import copy_as_dxf

        with copy_as_dxf(Path(path)) as (temp, engine):
            document, mode = read_dxf_safely(temp)
            document.filename = None
            return document, "DWG / " + engine + " / " + mode
    try:
        return ezdxf.readfile(str(path)), "utf-8/auto"
    except Exception as err1:
        try:
            return ezdxf.readfile(str(path), encoding="gbk"), "gbk"
        except Exception:
            try:
                doc, _auditor = recover.readfile(str(path))
                return doc, "recover"
            except Exception as err3:
                raise RuntimeError(f"无法读取 DXF ({path.name}): {err1} | {err3}") from err3


def clean_cad_text(raw: str) -> str:
    """清理常见 CAD 控制符（%%d/%%c/%%p 等）并统一换行。"""
    s = re.sub(r"\\U\+([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), raw)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\\P", "\n").replace("\\p", "\n")
    s = re.sub(r"%%[dD]", "°", s)
    s = re.sub(r"%%[cC]", "Φ", s)
    s = re.sub(r"%%[pP]", "±", s)
    s = re.sub(r"%%[uUoO]", "", s)
    return re.sub(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", "", s).strip()


def extract_mtext_plain(entity) -> str:
    try:
        raw = entity.plain_text()
    except Exception:
        raw = getattr(entity, "text", "")
    return clean_cad_text(raw)


def read_native_table(entity, drawing: Drawing, anchor: TextItem):
    """保留 ACAD_TABLE 的原始行列。缺失单元格时不把后文向前错移。"""
    try:
        from ezdxf.entities.acad_table import read_acad_table_content

        nrows = entity.dxf.get("n_rows", 0)
        ncols = entity.dxf.get("n_cols", 0)
        if nrows < 1 or ncols < 1 or ncols > 16384 or nrows * ncols > MAX_BLOCK_ENTITIES:
            raise ValueError("行列数缺失或超过处理上限")
        rows = read_acad_table_content(entity)
        if len(rows) != nrows or any(len(row) != ncols for row in rows):
            raise ValueError("单元格数量与声明的行列数不符")
        values = [[clean_cad_text(plain_mtext(s)) for s in row] for row in rows]
    except (ImportError, AttributeError, TypeError, IndexError, ValueError, ezdxf.DXFError) as exc:
        drawing.warnings.add(f"未读取原生表格 {anchor.handle}，请核对源表。{exc}")
        return
    if any(any(row) for row in values):
        drawing.native_tables.append(NativeTable(drawing.layout, anchor, values))


def get_text_anchor(entity) -> tuple[float, float]:
    try:
        _align, p1, p2 = entity.get_placement()
        pt = p2 if p2 is not None else p1
        pt = entity.ocs().to_wcs(pt)
        return (float(pt.x), float(pt.y))
    except Exception:
        pt = entity.dxf.insert
        return (float(pt.x), float(pt.y))


def dedupe_ring_points(pts: list[tuple[float, float]], tol: float = 1e-3) -> list[tuple[float, float]]:
    if not pts:
        return []
    cleaned = [pts[0]]
    for p in pts[1:]:
        if math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) > tol:
            cleaned.append(p)
    if (
        len(cleaned) >= 2
        and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) <= tol
    ):
        cleaned.pop()
    return cleaned


def make_poly_shape(
    layer: str, raw_pts: list[tuple[float, float]], is_closed: bool, handle: str
) -> PolyShape | None:
    if len(raw_pts) < 3:
        return None
    closed = is_closed or (math.hypot(raw_pts[0][0] - raw_pts[-1][0], raw_pts[0][1] - raw_pts[-1][1]) <= 1e-2)
    if not closed:
        return None
    pts = dedupe_ring_points(raw_pts)
    if len(pts) < 3:
        return None

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    bb_w = max_x - min_x
    bb_h = max_y - min_y

    if len(pts) == 4:
        e1 = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        e2 = math.hypot(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
        min_side, max_side = sorted((e1, e2))
    else:
        min_side, max_side = sorted((bb_w, bb_h))

    area = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    area = abs(area) / 2.0

    return PolyShape(
        layer=layer,
        pts=pts,
        bbox=(min_x, min_y, max_x, max_y),
        width=bb_w,
        height=bb_h,
        min_side=min_side,
        max_side=max_side,
        area=area,
        handle=handle,
    )


def is_xref_name(name: str) -> bool:
    return bool(re.search(r"\$\d+\$|DorLib|WINLIB", name, re.IGNORECASE))


def layer_key(name: str) -> str:
    return re.sub(r"[\s_-]", "", normalize_text(name)).casefold()


def line_rectangles(layer: str, segments: list[tuple]) -> list[PolyShape]:
    """只接受四条直线形成的独立闭环，不拼接相交的尺寸线或表格线。"""
    edges = defaultdict(set)
    handles = {}
    for start, end, handle in segments:
        a, b = (tuple(round(v, 3) for v in point) for point in (start, end))
        if a == b:
            continue
        edges[a].add(b)
        edges[b].add(a)
        handles[a, b] = handles[b, a] = handle
    seen = set()
    shapes = []
    for start in edges:
        if start in seen or len(edges[start]) != 2:
            continue
        pts = [start]
        for _ in range(3):
            choices = edges[pts[-1]].difference(pts)
            if not choices:
                break
            pts.append(min(choices))
        if len(pts) != 4 or start not in edges[pts[-1]] or any(len(edges[p]) != 2 for p in pts):
            continue
        shape = make_poly_shape(layer, pts, True, handles[start, pts[1]])
        if (
            shape
            and shape.area > 0
            and math.isclose(shape.area, shape.min_side * shape.max_side, rel_tol=1e-5)
        ):
            shapes.append(shape)
            seen.update(pts)
    return shapes


def scan_layout(layout, frame_layers=FRAME_LAYERS, part_layers=PROCESS_LAYERS, drawing_unit="mm") -> Drawing:
    """所有坐标变换到本布局。INSERT 自身的 ATTRIB 已经位于父坐标系。"""
    drawing = Drawing(layout.name)
    frames = {layer_key(n) for n in frame_layers}
    parts = {layer_key(n) for n in part_layers}
    if frames & parts:
        raise ValueError("图框与部件不能使用同一个图层")
    lines = defaultdict(list)
    block_cache = {}
    expanded = 0

    def add_shape(shape, axes):
        if not shape or not shape.area:
            return
        if layer_key(shape.layer) in frames:
            if shape.max_side >= MIN_FRAME_SIDE:
                shape.axes = axes
                drawing.frames.append(shape)
        elif shape.max_side >= MIN_PART_SIDE:
            drawing.parts.append(shape)

    def visit(entities, transform: Matrix44, inherited="0", path="", ancestors=()):
        nonlocal expanded

        def xy(point):
            p = transform.transform(point)
            return p.x, p.y

        u, v = transform.transform_direction((1, 0, 0)), transform.transform_direction((0, 1, 0))
        scale = v.magnitude
        axes = None
        if u.y or v.x or u.x < 0 or v.y < 0:
            # 二维仿射基的逆变换，保留两轴在图纸上的实际长度。
            det = u.x * v.y - u.y * v.x
            if det:
                axes = (
                    u.magnitude * v.y / det,
                    -u.magnitude * v.x / det,
                    -scale * u.y / det,
                    scale * u.x / det,
                )
        for index, entity in enumerate(entities):
            kind = entity.dxftype()
            if kind not in {
                "TEXT",
                "MTEXT",
                "INSERT",
                "LWPOLYLINE",
                "POLYLINE",
                "LINE",
                "ATTRIB",
                "ACAD_TABLE",
            }:
                continue
            if ancestors:
                expanded += 1
                if expanded > MAX_BLOCK_ENTITIES:
                    drawing.warnings.add("图块展开达到上限，未扫描部分嵌套内容")
                    return
            layer = entity.dxf.layer
            if kind == "ACAD_TABLE" and layer == "0" and hasattr(entity, "xtags"):
                # 部分版本的 ezdxf 用 DXFTagStorage 载入表，图层仅保存在原始组码 8。
                layer = entity.xtags.get_subclass("AcDbEntity").get_first_value(8, "0")
            if layer == "0":
                layer = inherited
            handle = path + (entity.dxf.handle or f"@{index}")
            if kind == "ACAD_TABLE":
                anchor = TextItem(
                    *xy(entity.dxf.get("insert", (0, 0, 0))), 1, "", False, handle, layer, "原生表格"
                )
                read_native_table(entity, drawing, anchor)
            elif kind in ("TEXT", "MTEXT", "ATTRIB"):
                # 新图的定位说明和板内身份标签不属于下料公式。
                if (
                    layer in {"AX-TEXT", "AX-TITLE", "AX-ID"}
                    and entity.has_xdata("AX_WOOD_1")
                    and list(entity.get_xdata("AX_WOOD_1")) == [(1000, "NOTE")]
                ):
                    continue
                multi = kind == "MTEXT"
                content = extract_mtext_plain(entity) if multi else clean_cad_text(entity.dxf.text)
                if not content or entity.dxf.get("invisible", 0):
                    continue
                x, y = xy(entity.dxf.insert if multi else get_text_anchor(entity))
                height = (entity.dxf.char_height if multi else entity.dxf.height) or 1.0
                source = "块内文字" if ancestors else "文字"
                # 定位图只读文字方向，不改变图框归属和解析坐标。
                angle, alignment = 0.0, 1 if multi else 7
                try:
                    turning = entity.get_rotation() if multi else entity.dxf.get("rotation", 0)
                    a = math.radians(turning)
                    dx, dy = math.cos(a), math.sin(a)
                    angle = math.degrees(math.atan2(dx * u.y + dy * v.y, dx * u.x + dy * v.x))
                    if multi:
                        alignment = entity.dxf.attachment_point
                except (ArithmeticError, ValueError, TypeError, AttributeError):
                    pass
                drawing.texts.append(
                    TextItem(x, y, height * scale, content, multi, handle, layer, source, angle, alignment)
                )
            elif kind == "INSERT":
                name = entity.dxf.name
                if is_xref_name(name) or is_xref_name(layer):
                    continue
                if len(ancestors) >= MAX_BLOCK_DEPTH or name in ancestors:
                    drawing.warnings.add("已跳过循环引用或嵌套层级过深的图块")
                    continue
                if name not in block_cache:
                    definition = entity.block()
                    if not definition or definition.block.is_xref:
                        block_cache[name] = ()
                    else:
                        block_cache[name] = tuple(
                            e
                            for e in definition
                            if e.dxftype() in ("TEXT", "MTEXT", "INSERT", "ACAD_TABLE")
                            or (
                                e.dxftype() in ("LWPOLYLINE", "POLYLINE", "LINE")
                                and (e.dxf.layer == "0" or layer_key(e.dxf.layer) in frames | parts)
                            )
                        )
                children = block_cache[name]
                if not children and not entity.attribs and name != "dop_壁灯":
                    continue
                for n, ins in enumerate(entity.multi_insert() if entity.mcount > 1 else [entity]):
                    if n:
                        expanded += 1
                    if expanded > MAX_BLOCK_ENTITIES:
                        drawing.warnings.add("图块展开达到上限，未扫描部分嵌套内容")
                        break
                    key = handle + (f"[{n}]" if n else "")
                    attrs, points = {}, [xy(ins.dxf.insert)]
                    text_height = 0
                    for att in ins.attribs:
                        tag = att.dxf.tag.strip()
                        val = clean_cad_text(att.dxf.text)
                        if not tag or not val:
                            continue
                        text_height = max(text_height, (att.dxf.height or 0) * scale)
                        attrs[tag] = val
                        ax, ay = xy(get_text_anchor(att))
                        points.append((ax, ay))
                        if tag in ("下单日期", "日期", "产品名称", "客户姓名", "客户名称", "项目名称"):
                            val = f"{tag}：{val}"
                        elif not FORMULA_RE.search(normalize_text(val)):
                            continue
                        drawing.texts.append(
                            TextItem(
                                ax,
                                ay,
                                att.dxf.height * scale,
                                val,
                                True,
                                f"{key}/{att.dxf.handle or tag}",
                                layer,
                                "块属性",
                            )
                        )
                    if attrs or name == "dop_壁灯":
                        drawing.blocks.append(BlockInfo(name, layer, attrs, points, key, text_height))
                    if children and expanded <= MAX_BLOCK_ENTITIES:
                        try:
                            matrix = ins.matrix44() @ transform
                        except (ValueError, ZeroDivisionError):
                            drawing.warnings.add(f"图块 {name} 变换无效，已跳过块内文字")
                            continue
                        visit(children, matrix, layer, key + "/", ancestors + (name,))
            elif layer_key(layer) in frames | parts:
                if kind == "LINE":
                    lines[layer, path, axes].append((xy(entity.dxf.start), xy(entity.dxf.end), handle))
                elif kind == "LWPOLYLINE":
                    add_shape(
                        make_poly_shape(
                            layer, [xy(p) for p in entity.vertices_in_wcs()], entity.closed, handle
                        ),
                        axes,
                    )
                elif entity.is_2d_polyline:
                    add_shape(
                        make_poly_shape(
                            layer, [xy(p) for p in entity.points_in_wcs()], entity.is_closed, handle
                        ),
                        axes,
                    )

    visit(layout, Matrix44.scale(MM_SCALE[drawing_unit]))
    for (layer, _, axes), segments in lines.items():
        for shape in line_rectangles(layer, segments):
            add_shape(shape, axes)
    drawing.frames.sort(key=lambda sh: sh.area)
    drawing.parts.sort(key=lambda sh: sh.area)
    return drawing
