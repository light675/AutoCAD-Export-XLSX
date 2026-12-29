# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""跨会话的逐板号复核。每次追加一份独立记录，历史进度只读，成品报告仍需重新实测。"""

from __future__ import annotations

import hashlib
from dataclasses import asdict

from drawing.contracts.codec import decode, encode
from drawing.millwork.evidence import _clean, audit_id, validate_notes
from drawing.millwork.inspection import Audit
from drawing.millwork.workflow import stage

from .workspace import Workspace

BATCH_LIMIT = 80
MAX_BYTES = 128 * 1024


def _digest(data):
    return hashlib.sha256(encode(data)).hexdigest()


def _read(workspace, checkpoint, key, model, total):
    """每批只保存新增意见，并核对前一批摘要。不接受自定义路径。"""
    seen = set()
    rows = []
    expected = last_digest = ""
    while checkpoint:
        if checkpoint in seen or len(seen) >= total:
            raise ValueError("复核进度存在重复或循环，请核对进度号。")
        seen.add(checkpoint)
        path = workspace.checkpoint(checkpoint)
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("单批复核记录过大，请检查文件。")
        data = decode(path.read_bytes())
        digest = data.pop("digest", None)
        if (
            data.keys() != {"checkpoint", "audit_id", "model", "previous", "previous_digest", "notes"}
            or data["checkpoint"] != checkpoint
            or data["audit_id"] != key
            or data["model"] != model
            or not isinstance(data["previous"], str)
            or not isinstance(data["previous_digest"], str)
            or bool(data["previous"]) != bool(data["previous_digest"])
            or digest != _digest(data)
            or expected
            and digest != expected
        ):
            raise ValueError("复核进度已变化，或与图纸、模型不匹配。请核对工作区和进度号。")
        batch = data["notes"]
        if not isinstance(batch, list) or not 1 <= len(batch) <= BATCH_LIMIT:
            raise ValueError("复核记录的批次内容不完整。")
        rows.extend(batch)
        if len(rows) > total:
            raise ValueError("记录数超过板号总数，请检查是否重复。")
        checkpoint = data["previous"]
        expected = data["previous_digest"]
        if len(seen) == 1:
            last_digest = digest
    return rows, last_digest


def _prepare(workspace, audit, identifier, model, checkpoint, notes):
    if not workspace.allow_output or not workspace.allow_dwg:
        raise ValueError("分批复核需要允许新建成果和 DWG 处理。")
    if not audit.items or audit_id(audit) != identifier:
        raise ValueError("图纸或实测数据已变化，请重新测量并开始新的复核。")
    model = _clean(model, "复核模型", 96)
    stored, digest = _read(workspace, checkpoint, identifier, model, len(audit.items))
    rows = stored + notes
    checked = validate_notes(audit, identifier, model, rows, partial=True).by_code() if rows else {}
    return model, checked, digest


def append_notes(workspace: Workspace, audit: Audit, identifier, model, notes, checkpoint=""):
    if not isinstance(notes, list) or len(notes) > BATCH_LIMIT:
        raise ValueError("每批最多保存 80 个板号。")
    model, checked, digest = _prepare(workspace, audit, identifier, model, checkpoint, notes)
    if notes:
        with stage(workspace.outputs(create=True), "分批复核") as (folder, dest):
            batch = {
                "checkpoint": dest.name,
                "audit_id": identifier,
                "model": model,
                "previous": checkpoint,
                "previous_digest": digest,
                "notes": [asdict(checked[row["code"]]) for row in notes],
            }
            payload = encode({**batch, "digest": _digest(batch)})
            if len(payload) > MAX_BYTES:
                raise ValueError("该批意见过长，请减少本次板号数。")
            (folder / "复核进度.json").write_bytes(payload)
        checkpoint = dest.name
    pending = [(i, item.code) for i, item in enumerate(audit.items) if item.code not in checked]
    return {
        "checkpoint": checkpoint,
        "audit_id": identifier,
        "total": len(audit.items),
        "reviewed": len(checked),
        "remaining": len(pending),
        "next_offset": pending[0][0] if pending else None,
        "pending_codes": [code for _, code in pending[:BATCH_LIMIT]],
        "ready_to_submit": not pending,
        "action": (
            "按待核板号继续，用最新进度号保存。请保留所有分批复核目录。"
            if pending
            else "已收齐。请用 submit_dwg_review 和本次 checkpoint 复测并导出正式报告。"
        ),
    }


def collect_notes(workspace, audit, identifier, model, checkpoint):
    _, checked, _ = _prepare(workspace, audit, identifier, model, checkpoint, [])
    missing = len(audit.items) - len(checked)
    if missing:
        raise ValueError(f"还有 {missing} 个板号未复核。请用 stage_dwg_review 继续。")
    return [asdict(checked[item.code]) for item in audit.items]
