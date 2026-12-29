# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将模型空间操作限定在单个输入、已生成作业及其版本内。"""

from __future__ import annotations

import json

from pydantic import StrictInt

from drawing.files import checksum
from drawing.millwork.workflow import DRAWING_DXF, SAMPLE_DXF
from drawing.sketch.operations import guide
from drawing.sketch.preview import preview
from drawing.sketch.service import DRAWING, RECORD, edit, inspect

from .workspace import JOB, Workspace, _ordinary


def drawing_path(workspace, source, *, edit_copy=False):
    match = JOB.fullmatch(source)
    if not match:
        return workspace.source(source, {".dxf"} if edit_copy else {".dxf", ".dwg"})
    allowed = {"绘图草案": DRAWING}
    if not edit_copy:
        allowed.update({"局部试画": SAMPLE_DXF, "全屋出图": DRAWING_DXF})
    folder = workspace.job(source, allowed)
    return _ordinary(folder / allowed[match[1]])


def register(expose, workspace: Workspace):
    @expose("查询毫米制草图操作", details=True)
    def sketch_actions() -> dict:
        """给出 draw_sketch 的操作名、参数和示例。编辑仅发布新副本，之前的版本始终保留。"""
        return guide()

    @expose("审查图纸和可补标范围", details=True)
    def review_drawing(
        source: str,
        source_sha256: str = "",
        offset: StrictInt = 0,
        limit: StrictInt = 30,
    ) -> dict:
        """只读。source 为图纸文件名、绘图草案、局部试画或全屋出图作业号。翻页需带原图指纹。"""
        return inspect(drawing_path(workspace, source), source_sha256, offset=offset, limit=limit)

    @expose("预览图纸或放大一处", details=True)
    def preview_drawing(
        source: str,
        source_sha256: str = "",
        box: list[float] | None = None,
        width: StrictInt = 960,
    ) -> dict:
        """只读 PNG 几何预览。source 为图纸或作业编号，box 使用图纸坐标 [左,下,右,上]，返回 data 为 base64。"""
        return preview(drawing_path(workspace, source), source_sha256, box=box, width=width)

    def save(source, source_sha256, operations, *, complete=False):
        def resolve():
            return drawing_path(workspace, source, edit_copy=True)

        return edit(
            resolve() if source else None,
            source_sha256,
            operations,
            lambda: workspace.outputs(create=True),
            parent=source,
            complete=complete,
            check_source=resolve,
        )

    @expose("批量绘制或编辑 DXF 副本", details=True, writes=True)
    def draw_sketch(operations: list[dict], source: str = "", source_sha256: str = "") -> dict:
        """按 sketch_actions 组合创建和编辑操作。留空新建毫米图，否则用 review_drawing 返回的指纹另存新版本。"""
        return save(source, source_sha256, operations)

    @expose("按实测几何补全矩形标注", details=True, writes=True)
    def complete_drawing(source: str, source_sha256: str) -> dict:
        """先 review_drawing，再在新副本中补齐轴对齐矩形的宽高标注并重新检查。不会删除原对象。"""
        return save(source, source_sha256, [], complete=True)

    @expose("撤回到上一个草图版本", details=True)
    def previous_drawing(job: str, source_sha256: str) -> dict:
        """只读返回上一版本及指纹，后续可从上一版继续编辑。若新建图没有上一版，则返回空图状态。"""
        folder = workspace.job(job, {"绘图草案"})
        file = _ordinary(folder / RECORD)
        if file.stat().st_size > 128 * 1024:
            raise ValueError("操作记录异常。")
        data = json.loads(file.read_text("utf8"))
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("source"), str)
            or not isinstance(data.get("parent_sha256"), str)
            or data.get("version") != "sketch-1"
            or data.get("sha256") != source_sha256
            or checksum(_ordinary(folder / DRAWING)) != source_sha256
        ):
            raise ValueError("草图或版本已变化，请重新审查。")
        source = data["source"]
        if source:
            parent = drawing_path(workspace, source, edit_copy=True)
            if checksum(parent) != data["parent_sha256"]:
                raise ValueError("上一版图纸已变化，不能撤回。")
        elif data["parent_sha256"]:
            raise ValueError("上一版记录不完整。")
        return {"source": source, "source_sha256": data["parent_sha256"], "empty": not source}
