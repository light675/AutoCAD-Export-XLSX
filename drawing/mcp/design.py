# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""资料预览与局部试画。文件名、权限、分页由 MCP 入口负责。"""

from __future__ import annotations

from dataclasses import asdict

from pydantic import StrictBool, StrictInt

from drawing.contracts.formats import TABLE
from drawing.millwork.knowledge import OPTIONAL, load_knowledge
from drawing.millwork.pictures import REFERENCE, picture
from drawing.millwork.sources import preview_design_sources as preview
from drawing.millwork.workflow import draw_design_sample as draw
from drawing.millwork.workflow import recheck_design_sample as recheck
from drawing.scans.types import SCAN_SUFFIXES

from .intake import _page, brief_summary
from .workspace import FOLDER, Workspace


def register_design(expose, workspace: Workspace):
    def knowledge(enabled=True):
        workspace.check()
        return load_knowledge(workspace.root / FOLDER).for_design(enabled)

    @expose("查找已审核的设计经验", details=True)
    def search_design_knowledge(
        section: str = "",
        room: str = "",
        material: str = "",
        offset: StrictInt = 0,
        limit: StrictInt = 30,
        knowledge_id: str = "",
    ) -> dict:
        """只返回当前项目已采用、适用于该房间及材料的做法。section 取 cabinets、cladding、casings 或 layers。"""
        _page(offset, limit)
        if section and section not in {*OPTIONAL, "layers"}:
            raise ValueError("请指定柜体、护墙板、门套或图层。")
        book = knowledge()
        if (offset or knowledge_id) and knowledge_id != book.digest:
            raise ValueError("请从第一页核对最新知识版本。")
        rows = book.search(section, room, material)
        return {
            "knowledge_id": book.digest,
            "total": len(rows),
            "offset": offset,
            "more": offset + limit < len(rows),
            "rows": [
                {k: v for k, v in asdict(r).items() if k != "reviewer"} for r in rows[offset : offset + limit]
            ],
        }

    @expose("查看参考图片或 PDF 单页", details=True)
    def preview_reference_image(reference: str, page: StrictInt = 1, source_sha256: str = "") -> dict:
        """只读预览。返回去除元数据的 JPEG 缩略图、页数和色彩分布。不能将像素当成现场尺寸。"""
        return picture(
            workspace.source(reference, SCAN_SUFFIXES), page=page, expected=source_sha256, include_image=True
        )

    def inputs(reference, materials):
        return workspace.source(reference, REFERENCE), workspace.source(materials, TABLE)

    @expose("合并参考图、用料和本次要求", details=True)
    def preview_design_sources(
        reference: str,
        materials: str,
        text: str,
        items: list[dict] | None = None,
        offset: StrictInt = 0,
        limit: StrictInt = 40,
        issue_offset: StrictInt = 0,
        design_id: str = "",
        use_knowledge: StrictBool = False,
    ) -> dict:
        """只读。reference 为毫米 DXF、已授权的 DWG、图片或单页 PDF。用料按编号列出。text 填原话。始终核对已采用规范，use_knowledge 另启用偏好和案例。翻页带 design_id。"""
        _page(offset, limit)
        _page(issue_offset, limit)
        if (offset or issue_offset) and not design_id:
            raise ValueError("继续核对时请带上第一页的 design_id。")
        design = preview(*inputs(reference, materials), text, items=items, knowledge=knowledge(use_knowledge))
        if design_id and design_id != design.design_id:
            raise ValueError("资料或要求已变化，请从第一页重新预览。")
        plan = design.plan
        check = brief_summary(plan, plan.brief.data, offset=issue_offset, limit=limit, include=True)
        draft = check.pop("brief", None)
        # Only a single-unit design uses a subset. Use the same numbered
        # positions as the DXF generator, including repeated piece codes.
        if plan.brief.ready and len(plan.units) == 1:
            sample = plan.sample(plan.units[0].key)
            check["sample_codes"] = [p.code for p in sample.units[0].positions]
        return {
            **design.summary(),
            "check": check,
            "draft": draft,
            "evidence": [asdict(f) for f in design.evidence[offset : offset + limit]],
            "offset": offset,
            "more": offset + limit < len(design.evidence),
            "action": (
                "请核对范围、来源及提示，按本次 design_id 调用 draw_design_sample。多个构件时先确认试画编号。"
                if plan.brief.ready
                else "请先核对冲突和缺项，补齐后重新预览。不要把缺少依据的草稿传给其他出图工具。"
            ),
        }

    @expose("按本次资料试画并复读 DXF", writes=True, details=True)
    def draw_design_sample(
        reference: str,
        materials: str,
        text: str,
        design_id: str,
        owner: str = "",
        items: list[dict] | None = None,
        use_knowledge: StrictBool = False,
    ) -> dict:
        """沿用预览的文件名、原话、items 和 design_id。仅一个构件时可省略 owner。只生成局部试画，用户本人确认前停在此步。"""
        job = draw(
            *inputs(reference, materials),
            text,
            design_id,
            lambda: workspace.outputs(create=True),
            owner=owner,
            items=items,
            knowledge=knowledge(use_knowledge),
            resolve_input=workspace.source,
        )
        return {
            **job.summary(),
            "design_id": design_id,
            "action": "局部 DXF 已复读。请使用者本人查看试画校样，确认前请勿出整套图。",
        }

    @expose("独立复核本次资料和试画", details=True)
    def recheck_design_sample(
        reference: str,
        materials: str,
        text: str,
        design_id: str,
        sample: str,
        items: list[dict] | None = None,
        use_knowledge: StrictBool = False,
        offset: StrictInt = 0,
        limit: StrictInt = 40,
    ) -> dict:
        """重新合并本次资料并复测试画，逐板号返回公式与几何。sample 为局部试画编号，不接收确认码。"""
        _page(offset, limit)
        data = recheck(
            *inputs(reference, materials),
            text,
            design_id,
            workspace.sample(sample),
            knowledge=knowledge(use_knowledge),
            items=items,
        )
        rows = data["parts"]
        return {
            **data,
            "parts": rows[offset : offset + limit],
            "total": len(rows),
            "offset": offset,
            "more": offset + limit < len(rows),
        }
