# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""批量绘图在内存副本中完成。按版本读取，整批回读通过后才发布到新目录。"""

from __future__ import annotations

import json
from pathlib import Path

import ezdxf
from ezdxf import zoom

from drawing.cad_query import CadReader
from drawing.contracts.formats import MAX_FILE
from drawing.files import checksum

from .operations import MAX_OPS, apply_operations
from .review import geometry_manifest, review_document

DRAWING = "绘图草案.dxf"
RECORD = "操作记录.json"


def load(path, expected=""):
    if path is None:
        if expected:
            raise ValueError("新图不可指定旧图指纹。")
        return ezdxf.new("R2018", units=4, setup=["linetypes"]), "", False
    path = Path(path)
    if (
        path.suffix.lower() not in {".dxf", ".dwg"}
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
        or not 0 < path.stat().st_size <= MAX_FILE
    ):
        raise ValueError("请选择不超过 32 MiB、无链接的 CAD 文件。")
    doc, mode, digest = CadReader().load(path, expected)
    return doc, digest, mode.endswith("recover")


def inspect(path, expected="", *, offset=0, limit=30):
    if offset and not expected:
        raise ValueError("请使用第一页的图纸指纹继续查看。")
    doc, digest, recovered = load(path, expected)
    result = review_document(doc, recovered=recovered)
    data = {"source_sha256": digest, "insunits": doc.units, **result.summary(offset, limit)}
    if result.managed and Path(path).suffix.lower() == ".dxf":
        from drawing.millwork.inspection import compare, read_dxf_contours, read_formulas

        try:
            formulas = read_formulas(path)
            measured = read_dxf_contours(doc)
            # 两路只比较下料清单与平面轮廓，ACIS 由独立的需求或 DWG 核验负责。
            formulas.model = None
            report = compare(formulas, measured)
            data["parts"] = {
                "matches": report.matches,
                "measured": len(measured.contours),
                "errors": report.errors[:8],
                "changes": [{"code": d.code, "fields": d.fields} for d in report.differences[:12]],
            }
        except ValueError as exc:
            data["parts"] = {"matches": False, "errors": [str(exc)[:300]]}
    if checksum(path) != digest:
        raise ValueError("审查期间图纸已变化。")
    return data


def edit(path, digest, operations, output, *, parent="", complete=False, check_source=None):
    from drawing.millwork.workflow import stage

    if path is not None and not digest:
        raise ValueError("请先审查原图，再带上 source_sha256 编辑副本。")
    if path is None and complete:
        raise ValueError("请先选择需要补全的图纸。")
    if path is not None and Path(path).suffix.lower() != ".dxf":
        raise ValueError("修改前请另存 DXF 副本，DWG 仅支持审查。")
    doc, before_id, recovered = load(path, digest)
    if recovered or doc.units != 4 or doc.dxfversion < "AC1015":
        raise ValueError("请选择无须恢复、单位为毫米的 DXF 2000 或更新版本。")
    before = review_document(doc)
    if path is not None and before.managed:
        raise ValueError("AX 图层由木作工具维护，请修改对应的需求并重新出图。")
    if complete:
        if operations:
            raise ValueError("自动补标不能混入编辑操作。")
        if before.errors:
            raise ValueError("请先核对原图问题。" + before.errors[0]["message"])
        operations = before.additions
        if not operations:
            return {"phase": "没有可自动补齐的标注", "source_sha256": before_id, "review": before.summary()}
        if len(operations) > MAX_OPS:
            raise ValueError("待补标注较多，请分区处理。")
    changes = apply_operations(doc, operations)
    after = review_document(doc)
    if after.errors:
        problem = after.errors[0]
        raise ValueError(f"草图未保存。图元 {problem['handle']}，{problem['message']}")
    if complete and (after.additions or after.dimensions != before.dimensions + len(operations)):
        raise ValueError("补标数量或覆盖位置与审查建议不符，未发布。")
    if path is None:
        zoom.extents(doc.modelspace(), factor=1.1)
    expected_geometry = geometry_manifest(doc)
    output = output() if callable(output) else Path(output)
    with stage(output, "绘图草案") as (folder, target):
        file = folder / DRAWING
        doc.saveas(file)
        saved, saved_id, repair = load(file)
        final = review_document(saved, recovered=repair)
        if (
            final.errors
            or final.counts != after.counts
            or geometry_manifest(saved) != expected_geometry
            or final.dimension_lines != after.dimension_lines
            or final.additions != after.additions
            or final.problems != after.problems
        ):
            raise ValueError("回读未通过，已取消本次绘制。")
        receipt = {
            "version": "sketch-1",
            "source": parent,
            "parent_sha256": before_id,
            "sha256": saved_id,
            "changes": changes,
            "before": before.summary(limit=8) if path else None,
            "review": final.summary(limit=8),
            "completed": complete,
        }
        (folder / RECORD).write_text(json.dumps(receipt, ensure_ascii=False, indent=2), "utf8")
        if path is not None and checksum(check_source() if check_source else path) != before_id:
            raise ValueError("生成期间原图已变化，请重新审查。")
        if checksum(file) != saved_id:
            raise ValueError("草图在复核后发生变化，未发布。")
    return {
        "phase": "副本已复查，待核对",
        "folder": target.name,
        "file": DRAWING,
        "source_sha256": saved_id,
        "parent": parent,
        "change_count": len(changes),
        "changes": changes,
        "review": final.summary(),
        "before": receipt["before"],
    }
