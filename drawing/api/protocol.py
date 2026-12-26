# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本机服务的无状态业务路由。只有 names/suggest 接收经过筛选的模型请求。"""

from __future__ import annotations

import os
from dataclasses import asdict, fields
from pathlib import Path

from desktop_models import VERSION
from drawing.cabinet import exchange
from drawing.cabinet.checks import Options, check_assembly
from drawing.cabinet.layout import Design, build
from drawing.cabinet.report import export_workbook
from drawing.cabinet.tryfit import JOINTS
from drawing.dwg import status as dwg_status
from drawing.naming.offline import LocalModel
from drawing.naming.provider import Config, request_prepared, safe_rows
from drawing.naming.save import write_names
from drawing.naming.source import inspect_table
from drawing.naming.suggest import plan_names
from drawing.scans.assets import CHECKSUMS, model_dir

from . import offers, revisions
from .documents import analyze, export_document, trial_assembly
from .schema import (
    CABINET,
    MAX_FILE,
    REFERENCES,
    SOURCE,
    TABLE,
    Invalid,
    check,
    edits,
    flag,
    output_file,
    project_from,
    save_file,
)

POST_ROUTES = {
    "/v1/offers/preview",
    "/v1/offers/export",
    "/v1/parse",
    "/v1/compare",
    "/v1/export",
    "/v1/names/preview",
    "/v1/names/suggest",
    "/v1/names/apply",
    "/v1/cabinets/check",
}


def health(model: Config | LocalModel | None = None):
    dwg = dwg_status() if os.getenv("CAD_EXPORT_API_DWG") == "1" else ""
    return {
        "version": VERSION,
        "api_version": 1,
        "max_file_bytes": MAX_FILE,
        "ai_enabled": model is not None,
        "ai_mode": "offline" if isinstance(model, LocalModel) else "service" if model else "disabled",
        "ocr_files_present": all((model_dir() / name).is_file() for name in CHECKSUMS),
        "dwg_reader": dwg or None,
        "extensions": sorted(SOURCE if dwg else SOURCE - {".dwg"}),
        "routes": sorted(POST_ROUTES),
    }


def _reference(data, root):
    if "reference" in data:
        return save_file(root, data["reference"], REFERENCES, role="reference")
    return None


def _parse(data, root):
    check(data, {"file", "project", "reference", "include_evidence"}, {"file"})
    source = save_file(root, data["file"])
    project = project_from(data.get("project", {}), root)
    return analyze(
        source, project, reference=_reference(data, root), include_evidence=flag(data, "include_evidence")
    )


def _export(data, root):
    check(data, {"file", "project", "document_id", "changes"}, {"file"})
    key, changes = edits(data)
    source = save_file(root, data["file"])
    project = project_from(data.get("project", {}), root)
    result = export_document(source, root / "output", project, changes=changes, document_id=key)
    return {
        "counts": result.counts,
        "issues": result.issues,
        "issues_truncated": len(result.issues) < result.counts["issues"],
        "file": output_file(Path(result.folder) / result.workbook),
    }


def _preview(data, root):
    check(data, {"file", "reference", "include_evidence"}, {"file"})
    verbose = flag(data, "include_evidence")
    source = save_file(root, data["file"], TABLE)
    plan = plan_names(source, _reference(data, root))
    rows = []
    for row in plan.sorted_items():
        info = {
            "id": row.key,
            "sheet": row.sheet,
            "row": row.row,
            "column": row.name_column,
            "mm": list(row.sizes),
            "qty": row.quantity,
            "code": row.code,
            "linked": [{"sheet": s, "row": r, "column": c} for s, r, c in row.linked],
        }
        if suggestion := plan.suggestions.get(row.key):
            info["suggestion"] = asdict(suggestion)
        if row.key in plan.alternatives:
            info["alternatives"] = plan.alternatives[row.key]
        if verbose:
            info.update(
                raw=row.raw,
                notes=row.notes,
                layer=row.layer,
                frame_handle=row.frame_handle,
                layout=row.layout,
                title=row.title,
            )
        rows.append(info)
    return {
        "document_id": plan.source.digest,
        "records": len(plan.source.rows),
        "rows": rows,
        "skipped": plan.source.skipped,
        "reference_count": plan.reference_count,
        "reference_id": plan.source.reference_digest or None,
        "headers": [asdict(h) for h in plan.source.headers.values()],
        "ai_rows": safe_rows(plan.sorted_items()),
    }


def _apply(data, root):
    check(data, {"file", "document_id", "changes"}, {"file", "changes", "document_id"})
    key, changes = edits(data, required=True)
    table = inspect_table(save_file(root, data["file"], TABLE))
    if key != table.digest:
        raise Invalid("文件与预览不一致，请重新读取。")
    result = write_names(table, changes)
    updated = sum(1 + len(row.linked) for row in table.missing if row.key in changes)
    return {"approved": len(changes), "updated_cells": updated, "file": output_file(result)}


def _suggest(data, model):
    if not model:
        raise Invalid("服务端未启用 AI 接口。")
    check(data, {"rows", "consent"}, {"rows", "consent"})
    if not flag(data, "consent"):
        raise Invalid("需要先确认本次发送范围。")
    rows = data["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 24:
        raise Invalid("模型请求应包含 1 到 24 个已预览的行。")
    proposals = model.suggest(rows) if isinstance(model, LocalModel) else request_prepared(model, rows)
    return {
        "suggestions": [asdict(s) for s in proposals.values()],
        "unresolved": [r["id"] for r in rows if r["id"] not in proposals],
    }


def _cabinet(data, root):
    sources = {"assembly", "design", "file"}
    check(data, sources | {"trial", "unit", "options", "include_excel", "include_model", "project"})
    if len(data.keys() & sources) != 1:
        raise Invalid("请从 assembly、design、file 中选择一种输入。")
    args = data.get("options", {})
    check(args, {f.name for f in fields(Options)}, name="options")
    unit = data.get("unit", "mm")
    if unit not in ("mm", "cm", "m", "in") or unit != "mm" and "file" not in data:
        raise Invalid("三维参数或坐标 JSON 只接受毫米。unit 仅供 DWG 或 DXF 指定几何单位。")
    project = project_from(data.get("project", {}), root)
    if "trial" in data:
        trial = data["trial"]
        check(trial, {"id", "confirmed", "joint", "rear"}, {"id", "confirmed"}, name="trial")
        if "file" not in data or "unit" in data or not flag(trial, "confirmed"):
            raise Invalid("试拼需要原 file、相同 project 和明确确认，几何单位请在 project 中指定。")
        joint = trial.get("joint")
        if "joint" in trial and (not isinstance(joint, str) or joint not in JOINTS):
            raise Invalid("请核对试拼接法。")
        if not isinstance(trial["id"], str) or len(trial["id"]) != 64:
            raise Invalid("请提交此次解析返回的试拼 ID。")
        rear = flag(trial, "rear", True)
        source = save_file(root, data["file"], SOURCE)
        assembly = trial_assembly(source, trial["id"], project, joint=joint, rear=rear)
    elif "design" in data:
        design = data["design"]
        check(design, {f.name for f in fields(Design)}, name="design")
        assembly = build(Design(**design))
    elif "assembly" in data:
        assembly = exchange.from_payload(data["assembly"])
    else:
        source = save_file(root, data["file"], CABINET)
        if source.suffix.casefold() not in (".dxf", ".dwg") and unit != "mm":
            raise Invalid("坐标表或 JSON 只接受毫米。")
        assembly = exchange.read_model(source, unit=unit)
    report = check_assembly(assembly, Options(**args))
    response = {
        "panels": len(assembly.panels),
        "inferred": assembly.inferred,
        "pairs": report.pairs,
        "notes": report.notes,
        "options": asdict(report.options),
        "findings": [asdict(f) for f in report.findings],
        "door_travel": [asdict(t) for t in report.travel],
        "contacts": len(report.joints),
        "joints": [asdict(j) for j in report.joints[:5000]],
        "joints_truncated": len(report.joints) > 5000,
    }
    if flag(data, "include_model"):
        response["assembly"] = exchange.to_payload(assembly)
    if flag(data, "include_excel"):
        path = export_workbook(report, root / "柜体结构检查.xlsx", project)
        response["file"] = output_file(path)
    return response


def dispatch(route: str, data: dict, root: Path, model: Config | LocalModel | None = None):
    """root 为本请求独有的临时目录。数据结果只包含内容，不返回服务器本机路径。"""
    if route == "/v1/names/suggest":
        return _suggest(data, model)
    handler = {
        "/v1/offers/preview": offers.preview,
        "/v1/offers/export": offers.export,
        "/v1/parse": _parse,
        "/v1/compare": revisions.compare,
        "/v1/export": _export,
        "/v1/names/preview": _preview,
        "/v1/names/apply": _apply,
        "/v1/cabinets/check": _cabinet,
    }.get(route)
    if handler is None:
        raise Invalid("接口路径不存在。")
    return handler(data, root)
