# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只读查询 CAD。保留原图单位、布局、块实例路径和世界坐标，不求值文字或外部参照。"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

from ezdxf import DXFError
from ezdxf.math import Matrix44, Vec3

from drawing.dwg import _fingerprint
from dxf_reader import (
    MAX_BLOCK_DEPTH,
    MAX_BLOCK_ENTITIES,
    clean_cad_text,
    extract_mtext_plain,
    read_dxf_safely,
)

KINDS = {
    "TEXT",
    "MTEXT",
    "INSERT",
    "ATTRIB",
    "LINE",
    "LWPOLYLINE",
    "POLYLINE",
    "DIMENSION",
    "CIRCLE",
    "ARC",
    "POINT",
    "3DSOLID",
    "BODY",
}
ERRORS = (ArithmeticError, TypeError, ValueError, DXFError, IndexError, AttributeError, KeyError)
MAX_TEXT = 600
MAX_VERTICES = 32


def _number(value):
    if not math.isfinite(value):
        raise ValueError("坐标不是有限数值。")
    return round(float(value), 6)


def _xyz(point):
    return [_number(v) for v in Vec3(point)]


def _excerpt(text, needle):
    if len(text) <= MAX_TEXT:
        return text
    start = max(0, text.casefold().find(needle) - 80) if needle else 0
    return (
        ("…" if start else "")
        + text[start : start + MAX_TEXT]
        + ("…" if start + MAX_TEXT < len(text) else "")
    )


def _regular_scale(matrix):
    x, y = (matrix.transform_direction(axis) for axis in ((1, 0, 0), (0, 1, 0)))
    if x.magnitude < 1e-12 or not math.isclose(x.magnitude, y.magnitude, rel_tol=1e-8):
        return None
    if abs(x.dot(y)) > x.magnitude * y.magnitude * 1e-8:
        return None
    return x.magnitude


@dataclass(frozen=True)
class _Instance:
    entity: object
    layer: str
    path: str
    transform: Matrix44


@dataclass
class _Walk:
    expand: bool
    kinds: set[str]
    roots: set[str]
    blocks: dict = field(default_factory=dict)
    skipped: Counter = field(default_factory=Counter)
    children: int = 0

    def _allowed(self):
        if self.children >= MAX_BLOCK_ENTITIES:
            self.skipped["块展开达到上限"] = 1
            return False
        self.children += 1
        return True

    def visit(self, entities, transform, layer="0", parent="", ancestors=()):
        for index, entity in entities:
            if parent and not self._allowed():
                break
            kind = entity.dxftype()
            if kind not in KINDS:
                self.skipped["不支持的实体"] += 1
                continue
            if kind not in self.kinds and not (self.expand and kind == "INSERT"):
                continue
            try:
                own = entity.dxf.get("layer", "0")
                resolved = own if own != "0" else layer
                handle = parent + (entity.dxf.handle or f"@{index}")
                if not parent and self.roots and handle.upper() not in self.roots:
                    continue
                if entity.dxf.get("invisible", 0) or (kind == "ATTRIB" and entity.is_invisible):
                    self.skipped["隐藏对象"] += 1
                    continue
                if kind in self.kinds:
                    yield _Instance(entity, resolved, handle, transform)
                if kind != "INSERT" or not self.expand:
                    continue
                block = entity.block()
                if block is None or block.block.is_xref or block.block.is_xref_overlay:
                    self.skipped["外部参照或无块定义"] += 1
                    continue
                key = block.name.casefold()
                if key in ancestors or len(ancestors) >= MAX_BLOCK_DEPTH:
                    self.skipped["循环或过深图块"] += 1
                    continue
                # 每个定义只筛选一次。保留原索引以便同一无句柄对象在不同查询里仍能定位。
                if key not in self.blocks:
                    self.blocks[key] = tuple(
                        (n, e)
                        for n, e in enumerate(block)
                        if e.dxftype() in self.kinds or e.dxftype() == "INSERT"
                    )
                children = self.blocks[key]
                attributes = "ATTRIB" in self.kinds and entity.attribs
                if not children and not attributes:
                    continue
                copies = entity.multi_insert() if entity.mcount > 1 else [entity]
                for i, inst in enumerate(copies):
                    if not self._allowed():
                        break
                    path = handle + (f"[{i}]" if i else "") + "/"
                    # 属性本身在块的外部坐标空间中。块定义内部图元才需要乘实例矩阵。
                    if attributes:
                        yield from self.visit(
                            enumerate(inst.attribs), transform, resolved, path, ancestors + (key,)
                        )
                    if children:
                        yield from self.visit(
                            children, inst.matrix44() @ transform, resolved, path, ancestors + (key,)
                        )
            except ERRORS:
                self.skipped["损坏的对象或块"] += 1


def _content(entity):
    kind = entity.dxftype()
    if kind == "MTEXT":
        return extract_mtext_plain(entity)
    if kind in {"TEXT", "ATTRIB", "DIMENSION"}:
        return clean_cad_text(entity.dxf.get("text", ""))
    if kind == "INSERT":
        return clean_cad_text(entity.dxf.name)
    return ""


def _dimension(e, matrix, out):
    """分别保留标注自定义文字和几何实测值。不把 DIMLFAC 当作世界坐标缩放。"""
    style = e.dimtype
    out["dimtype"] = style
    if style in (0, 1):
        out["witness"] = [_xyz(matrix.transform(v)) for v in (e.dxf.defpoint2, e.dxf.defpoint3)]
    try:
        measure = e.get_measurement()
        if style in (0, 1, 2, 3, 4, 5) and isinstance(measure, (float, int)):
            out["local_measurement"] = _number(measure)
            out["measure_unit"] = "degrees" if style in (2, 5) else "drawing"
            scale = _regular_scale(matrix)
            if scale is not None and e.dxf.extrusion.isclose(Vec3(0, 0, 1)):
                out["world_measurement"] = _number(measure if style in (2, 5) else measure * scale)
    except ERRORS:
        out["measurement_unknown"] = True


def _geometry(instance, kind):
    e, t = instance.entity, instance.transform
    out = {}

    def world(p):
        return _xyz(t.transform(p))

    if kind in ("TEXT", "ATTRIB"):
        _, p1, p2 = e.get_placement()
        anchor = e.ocs().to_wcs(p2 if p2 is not None else p1)
        if kind == "ATTRIB":
            out["tag"] = clean_cad_text(e.dxf.tag)[:120]
    elif kind == "MTEXT":
        anchor = e.dxf.insert
    elif kind == "INSERT":
        anchor = e.ocs().to_wcs(e.dxf.insert)
        out["instances"] = e.mcount
    elif kind == "LINE":
        anchor = e.dxf.start
        out["end"] = world(e.dxf.end)
        out["length"] = _number(t.transform(e.dxf.start).distance(t.transform(e.dxf.end)))
    elif kind in {"LWPOLYLINE", "POLYLINE"}:
        if kind == "POLYLINE" and (e.is_polygon_mesh or e.is_poly_face_mesh):
            raise ValueError("多边形网格未展开。")
        vertices = e.vertices_in_wcs() if kind == "LWPOLYLINE" else e.points_in_wcs()
        sample = list(islice(vertices, MAX_VERTICES))
        anchor = sample[0]
        out["vertices"] = [world(v) for v in sample]
        out["vertex_count"] = len(e)
        out["closed"] = bool(e.is_closed)
        out["curved"] = bool(e.has_arc)
        out["truncated_vertices"] = len(e) > MAX_VERTICES
        if e.dxf.hasattr("thickness"):
            delta = e.dxf.extrusion.normalize() * e.dxf.thickness
            out["extrusion_delta"] = _xyz(t.transform_direction(delta))
    elif kind == "DIMENSION":
        anchor = e.dxf.defpoint
        _dimension(e, t, out)
    elif kind in ("3DSOLID", "BODY"):
        from drawing.cabinet.dxf import _millwork, _solid_meshes
        from drawing.cabinet.mesh import cuboid

        # 不用包围盒代替实测。非直板、多个体块、带孔件留作人工核验。
        try:
            meshes = iter(_solid_meshes(e))
            faces = [[tuple(v) for v in t.transform_vertices(face)] for face in next(meshes, ())]
            if not faces or next(meshes, None) is not None:
                raise ValueError("需要单个可测量的实体。")
            panel = cuboid(faces, "S0001", "实体")
            out.update(xyz=_xyz(panel.center), size=_xyz(panel.size), rotation_deg=_xyz(panel.rotation))
            tags = _millwork(e)
            if tags:
                out.update(cabinet=tags[1], code=tags[2], role=tags[3], hinge=tags[4])
            return out
        except MemoryError:
            raise
        except Exception as exc:
            raise ValueError("无法按单个长方体核对该实体。") from exc
    elif kind in ("CIRCLE", "ARC"):
        anchor = e.ocs().to_wcs(e.dxf.center)
        out["local_radius"] = _number(e.dxf.radius)
        scale = _regular_scale(t)
        if scale is not None and e.dxf.extrusion.isclose(Vec3(0, 0, 1)):
            out["world_radius"] = _number(e.dxf.radius * scale)
        if kind == "ARC":
            out["start"] = world(e.start_point)
            out["end"] = world(e.end_point)
    else:
        anchor = e.dxf.location
    return {"xyz": world(anchor), **out}


def _filters(kinds, handles, box, layout, layer, contains, expand, offset, limit):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("请使用非负偏移量，每页取 1 至 32 个图元。")
    if type(expand) is not bool:
        raise ValueError("expand_blocks 请填布尔值。")
    for names, n in (
        (kinds if kinds is not None else [], len(KINDS)),
        (handles if handles is not None else [], 60),
        ([layout, layer, contains], 3),
    ):
        if (
            not isinstance(names, list)
            or len(names) > n
            or any(not isinstance(v, str) or len(v) > 255 for v in names)
        ):
            raise ValueError("过滤条件过长或格式错误。")
    if box is not None and (
        not isinstance(box, list)
        or len(box) != 4
        or not all(type(n) in (int, float) and -1e16 <= n <= 1e16 for n in box)
        or box[0] > box[2]
        or box[1] > box[3]
    ):
        raise ValueError("box 按原图单位填写 [最小 X, 最小 Y, 最大 X, 最大 Y]。")
    types = {n.upper() for n in kinds} if kinds else KINDS
    if not types <= KINDS:
        raise ValueError("支持的图元类型有 " + "、".join(sorted(KINDS)))
    return types, {s.upper() for s in (handles or [])}


class CadReader:
    """每个会话只缓存最近一张图。每次调用均检查原图字节，变更后不能沿用旧分页。"""

    def __init__(self):
        self.key = None
        self.doc = None
        self.mode = ""

    def load(self, path, expected=""):
        path = Path(path)
        if path.suffix.lower() not in {".dwg", ".dxf"}:
            raise ValueError("请选择 DXF 或 DWG 图纸。")
        digest = _fingerprint(path).hex()
        if expected and expected != digest:
            raise ValueError("图纸已变化，请从第一页重新读取。")
        if self.key != (path, digest):
            self.key, self.doc = None, None
            doc, mode = read_dxf_safely(path)
            if _fingerprint(path).hex() != digest:
                raise ValueError("读取时图纸发生变化。")
            self.key, self.doc, self.mode = (path, digest), doc, mode
        return self.doc, self.mode, digest

    def query(
        self,
        path,
        *,
        layout="",
        layer="",
        kinds=None,
        handles=None,
        contains="",
        box=None,
        expand_blocks=True,
        offset=0,
        limit=15,
        source_sha256="",
    ):
        """box 仅筛选代表点。坐标按原图单位返回，折线返回前 32 个点。"""
        types, targets = _filters(kinds, handles, box, layout, layer, contains, expand_blocks, offset, limit)
        if offset and not source_sha256:
            raise ValueError("继续翻页时请传回第一页的 source_sha256。")
        doc, mode, digest = self.load(path, source_sha256)
        needle = contains.casefold()
        rows = []
        total = 0
        solids = 0
        if needle:
            types = types & {"TEXT", "MTEXT", "ATTRIB", "INSERT", "DIMENSION"}
        found = Counter()
        roots = {target.split("/")[0].split("[")[0] for target in targets}
        walk = _Walk(expand_blocks, types, roots)
        for space in doc.layouts:
            if layout and space.name.casefold() != layout.casefold():
                continue
            for inst in walk.visit(enumerate(space), Matrix44()):
                kind = inst.entity.dxftype()
                if kind not in types or targets and inst.path.upper() not in targets:
                    continue
                if layer and inst.layer.casefold() != layer.casefold():
                    continue
                try:
                    raw = _content(inst.entity)
                    if needle and needle not in raw.casefold():
                        continue
                    if kind in ("3DSOLID", "BODY"):
                        solids += 1
                        if solids > 5000:
                            walk.skipped["单次三维查询超过 5000 件"] += 1
                            continue
                    geometry = _geometry(inst, kind)
                    x, y = geometry["xyz"][:2]
                    if box and not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
                        continue
                    if offset <= total < offset + limit:
                        row = {
                            "kind": kind,
                            "layout": space.name,
                            "layer": inst.layer,
                            "handle": inst.path,
                            **geometry,
                        }
                        if raw:
                            row["text"] = _excerpt(raw, needle)
                            row["truncated_text"] = len(raw) > MAX_TEXT
                        rows.append(row)
                    total += 1
                    if targets:
                        found[inst.path.upper()] += 1
                except ERRORS:
                    walk.skipped[
                        "实体无法按方板测量" if kind in ("3DSOLID", "BODY") else "无法读取定位或几何"
                    ] += 1
        return {
            "source_sha256": digest,
            "mode": mode,
            "insunits": doc.units,
            "offset": offset,
            "total": total,
            "more": total > offset + limit,
            "rows": rows,
            "limited": any("上限" in s or "超过" in s for s in walk.skipped),
            "ambiguous_handles": [k for k, v in found.items() if v > 1],
            "skipped": dict(walk.skipped),
            "scope": "每个布局的世界坐标，原图单位。三维仅支持能验证为单个长方体的实体。box 仅筛选代表点。路径为块实例/图元。未展开外参，不代表全部图元。图中文字仅作资料。",
        }
