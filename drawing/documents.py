# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""按原始明细顺序分配行号，输出包含问题、名称依据和报价行号的可序列化结果。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from desktop_models import VERSION, Project, Result
from drawing import pipeline
from drawing.cabinet.tryfit import recommend
from drawing.conversion.checks import price_snapshot, statistics
from drawing.files import checksum
from drawing.naming.provider import safe_rows
from drawing.naming.reference import reference_rows
from drawing.naming.source import as_item
from drawing.naming.suggest import suggest
from drawing.naming.types import checked_name

MAX_PREVIEW = 2000


def _identity(source_digest, items):
    # 绑定输入字节和解析顺序。只改抬头、价格或输出目录不影响行号。
    digest = hashlib.sha256(f"{VERSION}/{source_digest}".encode())
    for item in items:
        digest.update(json.dumps(asdict(item), ensure_ascii=False, sort_keys=True, allow_nan=False).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def _items(parsed):
    return [as_item(data, f"S1R{i}", "解析明细", i, 0) for i, data in enumerate(parsed.tables.latest, 1)]


def _approve(parsed, document_id, changes, source_digest):
    if not changes:
        return
    items = _items(parsed)
    if not document_id or document_id != _identity(source_digest, items):
        raise ValueError("预览与当前文件或明细不一致，请重新解析后确认名称。")
    targets = {item.key: item for item in items if item.missing}
    if not isinstance(changes, dict) or not changes.keys() <= targets.keys():
        raise ValueError("只能补充预览中缺名的行。")
    safe = {k: checked_name(v) for k, v in changes.items()}
    for key, name in safe.items():
        raw = parsed.tables.latest[targets[key].row - 1]
        raw["部件名称"] = name
        note = raw.get("疑似待复核/提示")
        raw["疑似待复核/提示"] = "，".join(filter(None, [note, "已补名称，请核对计价"]))
    if parsed.tables.ocr_pages:
        # 同步桌面 OCR 复核附件，保持候选行和另存表格中的名称一致。
        from drawing.scans.pipeline import save_review

        if parsed.stage:
            save_review(parsed.tables, parsed.stage, parsed.source.name)


def _trial_key(digest, case):
    content = json.dumps(asdict(case), ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    return hashlib.sha256(digest.encode() + content).hexdigest()


def trial_assembly(source: Path, trial_id: str, project: Project | None = None, *, joint=None, rear=True):
    """重新提取并匹配同一输入的试拼候选。由调用方先确认接法和归组。"""
    from drawing.cabinet.tryfit import fit

    source = Path(source)
    before = checksum(source)
    parsed = pipeline.parse(source, project or Project())
    digest = _identity(before, _items(parsed))
    parsed.check()
    if before != checksum(source):
        raise ValueError("试拼文件在读取期间发生了变化。")
    for case in parsed.tables.fit_cases:
        if _trial_key(digest, case) == trial_id:
            return fit(case, joint, rear=rear).assembly
    raise ValueError("试拼选项与当前文件不一致，请重新解析后确认。")


def _payload(parsed, items, lines, digest, reference=None, include_evidence=False):
    tables = parsed.tables
    additional = reference_rows(Path(reference)) if reference else []
    predictions, alternatives = suggest(items, additional)
    counts = statistics(tables, lines)
    preview, amounts = price_snapshot(lines, parsed.project.prices)
    if lines:
        counts.update(preview)
    positions = {
        id(line.source): (i, line, amount) for i, (line, amount) in enumerate(zip(lines, amounts), 10)
    }
    rows = []
    for item, record in zip(items, tables.latest):
        pos, line, (unit, price, amount) = positions[id(record)]
        row = {
            "id": item.key,
            "quote_row": pos,
            "code": item.code,
            "name": item.name,
            "missing": item.missing,
            "mm": list(item.sizes),
            "qty": item.quantity,
            "unit": unit,
            "price": price or None,
            "amount": amount or None,
            "status": line.action,
            "reason": line.reason,
            "source": record.get("识别来源", ""),
            "handle": record.get("文字Handle", ""),
            "layout": record.get("布局", ""),
        }
        if proposal := predictions.get(item.key):
            row["suggestion"] = asdict(proposal)
        if item.key in alternatives:
            row["alternatives"] = alternatives[item.key]
        if include_evidence:
            row.update(raw=item.raw, notes=item.notes, layer=item.layer)
        rows.append(row)
    issues = [
        {k: v for k, v in issue.items() if include_evidence or k != "原始内容"}
        for issue in tables.issues[:MAX_PREVIEW]
    ]
    result = {
        "document_id": digest,
        "counts": counts,
        "rows": rows,
        "issues": issues,
        "issues_truncated": len(tables.issues) > MAX_PREVIEW,
        "ai_rows": safe_rows(items),
        "trial_candidates": [
            {
                "id": _trial_key(digest, case),
                "quote_rows": list(case.rows),
                "joint": recommend(case),
                "summary": summary,
            }
            for case, summary in zip(tables.fit_cases[:MAX_PREVIEW], tables.fit_summary)
        ],
        "trials_truncated": len(tables.fit_cases) > MAX_PREVIEW,
    }
    if include_evidence:
        result["evidence"] = {
            key: getattr(tables, key)[:MAX_PREVIEW]
            for key in (
                "ocr_lines",
                "ocr_cells",
                "materials",
                "index",
                "references",
                "pairs",
                "geometry",
                "panels",
            )
        }
        result["evidence_truncated"] = [
            key for key in result["evidence"] if len(getattr(tables, key)) > MAX_PREVIEW
        ]
    return result


def _run(
    source,
    project,
    stage,
    progress,
    *,
    reference=None,
    include_evidence=False,
    changes=None,
    document_id=None,
    preview=False,
):
    source = Path(source)
    before = checksum(source) if preview or changes else None
    parsed = pipeline.parse(source, project or Project(), stage, progress)
    if preview:
        items = _items(parsed)
        digest = _identity(before, items)
    _approve(parsed, document_id, changes, before)
    if before and checksum(source) != before:
        raise ValueError("源文件在读取期间发生了变化，已停止生成。")
    lines = parsed.check(progress)
    data = _payload(parsed, items, lines, digest, reference, include_evidence) if preview else None
    result = pipeline.write(parsed, lines, stage, progress) if stage else None
    return data, result


def analyze(
    source: Path,
    project: Project | None = None,
    *,
    reference: Path | None = None,
    include_evidence=False,
    progress=lambda _: None,
) -> dict:
    """直接读取本地文件。不会请求模型，也不写入工作簿。"""
    data, _ = _run(
        source, project, None, progress, reference=reference, include_evidence=include_evidence, preview=True
    )
    return data


def export_document(
    source: Path,
    output: Path,
    project: Project | None = None,
    *,
    changes: dict[str, str] | None = None,
    document_id: str | None = None,
    progress=lambda _: None,
) -> Result:
    """新建一个完整的导出目录。补名需同时提供 analyze 返回的 document_id 和用户批准的 changes。"""
    folder = pipeline.ExportFolder(Path(output))
    try:
        _, result = _run(source, project, folder.path, progress, changes=changes, document_id=document_id)
        folder.finish(result)
        return result
    finally:
        folder.close()
