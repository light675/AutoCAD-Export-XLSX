# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从 DXF 读取可验证的实体，仅使用图形数据。保留嵌套图块、镜像、单位和来源句柄。"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from pathlib import Path

from ezdxf.math import Matrix44, Vec3

from dxf_reader import MAX_BLOCK_DEPTH, MAX_BLOCK_ENTITIES, MM_SCALE, is_xref_name, read_dxf_safely

from .mesh import components, cuboid
from .model import MAX_PANELS, ROLES, Assembly

SOLIDS = {"3DSOLID", "BODY"}
DISCRETE = {"MESH", "3DFACE"}
CANDIDATES = SOLIDS | DISCRETE | {"LWPOLYLINE", "POLYLINE", "SOLID", "TRACE", "INSERT"}


def _millwork(entity):
    """只识别随本软件出图的固定标记。坐标和尺寸仍取自真实实体。"""
    if not entity.has_xdata("AX_WOOD_1"):
        return ()
    values = tuple(tag.value for tag in entity.get_xdata("AX_WOOD_1") if tag.code == 1000)
    if entity.dxftype() == "LWPOLYLINE" and entity.dxf.layer == "AX-CUT" and values == ("FLAT",):
        return values
    if (
        entity.dxftype() == "3DSOLID"
        and entity.dxf.layer == "AX-3D"
        and len(values) == 5
        and values[0] == "ASSEMBLY"
        and re.fullmatch(r"[A-Z][A-Z0-9_-]{0,14}", values[1])
        and re.fullmatch(r"G[0-9]{4,6}", values[2])
        and values[3] in ROLES
        and values[4] in ("-", "left", "right")
    ):
        return values
    return ()


def _eligible(entity):
    kind = entity.dxftype()
    if kind in SOLIDS | DISCRETE | {"INSERT"}:
        return True
    if kind == "POLYLINE" and (entity.is_poly_face_mesh or entity.is_polygon_mesh):
        return True
    return kind in CANDIDATES and bool(entity.dxf.get("thickness", 0))


def _solid_meshes(entity):
    from ezdxf.acis import api

    bodies = api.load_dxf(entity)
    if not bodies:
        raise ValueError("没有可解析的 ACIS 数据。")
    for body in bodies:
        # mesh_from_body 可能跳过曲面和内圈。先拒绝这些实体，避免将带孔的件当实心板。
        for lump in body.lumps():
            for shell in lump.shells():
                for face in shell.faces():
                    if face.surface.type != "plane-surface" or len(face.loops()) != 1:
                        raise ValueError("ACIS 含曲面、孔洞或多个边界。")
                    if any(edge.edge.curve.type != "straight-curve" for edge in face.loop.coedges()):
                        raise ValueError("ACIS 含弧形边。")
        for mesh in api.mesh_from_body(body, merge_lumps=False):
            yield mesh.faces_as_vertices()


def _extruded_faces(entity):
    kind = entity.dxftype()
    if kind in ("SOLID", "TRACE"):
        raw = list(entity.wcs_vertices())
    elif kind == "LWPOLYLINE" and entity.closed and not entity.has_arc and not entity.has_width:
        raw = list(entity.vertices_in_wcs())
    elif (
        kind == "POLYLINE"
        and entity.is_2d_polyline
        and entity.is_closed
        and not entity.has_arc
        and not entity.has_width
    ):
        raw = list(entity.points_in_wcs())
    else:
        raise ValueError("仅支持无弧度、无宽度的闭合轮廓拉伸。")
    if raw and raw[0].isclose(raw[-1]):
        raw.pop()
    if len(raw) < 3:
        raise ValueError("拉伸轮廓缺少顶点。")
    direction = Vec3(entity.dxf.get("extrusion", (0, 0, 1))).normalize() * float(entity.dxf.thickness)
    upper = [p + direction for p in raw]
    faces = [raw, list(reversed(upper))]
    for i in range(len(raw)):
        faces.append((raw[i - 1], raw[i], upper[i], upper[i - 1]))
    return faces


def _entity_meshes(entity):
    from ezdxf.render import MeshBuilder

    kind = entity.dxftype()
    if kind in SOLIDS:
        yield from _solid_meshes(entity)
    elif kind == "MESH":
        yield MeshBuilder.from_mesh(entity).faces_as_vertices()
    elif kind == "POLYLINE" and (entity.is_poly_face_mesh or entity.is_polygon_mesh):
        yield MeshBuilder.from_polyface(entity).faces_as_vertices()
    else:
        yield _extruded_faces(entity)


def _transformed(vertices, transform):
    return [tuple(v) for v in transform.transform_vertices(vertices)]


class Reader:
    """实例状态限于一次读取，缓存图块候选实体，避免展开重复的二维图块。"""

    def __init__(self, unit="mm"):
        if unit not in MM_SCALE:
            raise ValueError("请选择 mm、cm、m 或 in 作为三维坐标单位。")
        self.scale = Matrix44.scale(MM_SCALE[unit])
        self.assembly = Assembly(origin=f"DXF 三维实体 · 坐标单位 {unit}")
        self.warnings = Counter()
        self.blocks = {}
        self.expanded = 0
        self.face_count = 0

    def _warn(self, kind, exc):
        message = (
            str(exc) if isinstance(exc, ValueError) and len(str(exc)) < 90 else "实体结构不受支持或数据异常。"
        )
        self.warnings[f"{kind} · {message}"] += 1

    def _insert(self, ref, parent, layout, layer, path, stack):
        name = ref.dxf.name
        if name in stack or len(stack) >= MAX_BLOCK_DEPTH:
            self.warnings["图块递归或层级过深，已跳过。"] += 1
            return
        if is_xref_name(name) or is_xref_name(layer):
            return
        if name not in self.blocks:
            block = ref.block()
            if block is None or block.block.is_xref:
                self.blocks[name] = []
            else:
                self.blocks[name] = [e for e in block if e.dxftype() in CANDIDATES and _eligible(e)]
        children = self.blocks[name]
        if not children:
            return
        for n, ins in enumerate(ref.multi_insert() if ref.mcount > 1 else [ref]):
            if self.expanded >= MAX_BLOCK_ENTITIES:
                self.warnings["三维图块展开达到上限，请拆分模型。"] += 1
                return
            transform = ins.matrix44() @ parent
            self._walk(children, transform, layout, layer, path + f"[{n}]/", (*stack, name))

    def _accept(self, faces, layer, location, layout, tags=()):
        parts = 0
        for component in components(faces):
            parts += 1
            if len(self.assembly.panels) >= MAX_PANELS:
                raise OverflowError("图纸中三维板件超过处理上限，请按柜体拆分。")
            code = f"S{len(self.assembly.panels) + 1:04d}"
            part_label = layer if layer not in ("0", "") else "未分类板件"
            try:
                panel = cuboid(
                    component,
                    code,
                    tags[2] + " " + ROLES[tags[3]] if tags else part_label[:256],
                    group=tags[1] if tags else layout,
                    role=tags[3] if tags else "auto",
                    hinge=tags[4] if tags and tags[4] != "-" else "",
                    source=f"{location} · 第 {parts} 个连通体",
                )
            except ValueError as exc:
                self._warn("非矩形实体", exc)
                continue
            self.assembly.panels.append(panel)
        if not parts:
            raise ValueError("未提取到可检查的面。")

    def _walk(self, entities, transform, layout, inherited="0", path="", stack=()):
        batches = defaultdict(list)
        handles = defaultdict(list)
        for entity in entities:
            kind = entity.dxftype()
            if kind not in CANDIDATES or not _eligible(entity):
                continue
            if stack:
                self.expanded += 1
                if self.expanded > MAX_BLOCK_ENTITIES:
                    self.warnings["已停止展开过多的嵌套图块。"] += 1
                    break
            layer = entity.dxf.layer if entity.dxf.layer != "0" else inherited
            handle = path + str(entity.dxf.get("handle") or "?")
            display = layer if layer != "0" or not stack else stack[-1]
            try:
                if kind == "INSERT":
                    self._insert(entity, transform, layout, layer, handle, stack)
                elif kind == "3DFACE":
                    self.face_count += 1
                    if self.face_count > 100000:
                        raise OverflowError("3DFACE 过多，请分块检查。")
                    batches[display].append(_transformed(entity.wcs_vertices(), transform))
                    handles[display].append(handle)
                else:
                    tags = _millwork(entity)
                    if tags == ("FLAT",):
                        self.warnings["下料摊开轮廓不参与三维装配"] += 1
                        continue
                    for mesh in _entity_meshes(entity):
                        faces = (_transformed(face, transform) for face in mesh)
                        self._accept(faces, display, f"{kind} #{handle}", layout, tags)
            except (MemoryError, OverflowError):
                raise
            except Exception as exc:
                # ezdxf 会为损坏的代理对象抛出多种底层异常。跳过单件并计入未覆盖说明。
                self._warn(kind, exc)
        for display, faces in batches.items():
            try:
                labels = ", ".join(handles[display][:8])
                self._accept(faces, display, f"3DFACE 组 #{labels}", layout)
            except ValueError as exc:
                self._warn("3DFACE", exc)

    def read(self, layouts) -> Assembly:
        try:
            for layout in layouts:
                self._walk(layout, self.scale, layout.name)
        except OverflowError as exc:
            # 不用已截断的板件集合给出完整装配结论。
            self.assembly.panels.clear()
            self.warnings[str(exc)] += 1
        self.assembly.notes.extend(
            f"{reason}（{count} 处）" for reason, count in self.warnings.most_common(40)
        )
        return self.assembly


def read_model(path: Path, unit="mm", layouts=()) -> Assembly:
    doc, mode = read_dxf_safely(path)
    names = {n.casefold() for n in layouts}
    selected = [s for s in doc.layouts if not names or s.name.casefold() in names]
    if names - {s.name.casefold() for s in selected}:
        raise ValueError("指定的三维布局不存在。")
    result = Reader(unit).read(selected)
    if mode.startswith("DWG /"):
        result.origin = result.origin.replace("DXF", "DWG")
        result.notes.append("只读转换自 DWG，请复核代理图元、块和外部参照。")
    if mode.endswith("recover"):
        result.notes.append("图纸以恢复模式读取，部分实体可能缺失。")
    return result
