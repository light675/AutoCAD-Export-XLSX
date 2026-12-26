# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""AI 复核以实际 DXF、DWG 文件的指纹和板件编号为依据，不能改写实测结果。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass

from .inspection import TOLERANCE, Audit, Measure


def audit_id(audit: Audit):
    if not audit.dxf_id or not audit.dwg_id:
        raise ValueError("缺少两份图纸的文件指纹。")
    return hashlib.sha256(
        json.dumps(
            asdict(audit), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def _clean(value, title, limit):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or re.search(r"[\x00-\x1f\ud800-\udfff\ufffe\uffff]", value)
    ):
        raise ValueError(f"{title}需填写 1 至 {limit} 个有效字符。")
    return value.strip()


@dataclass(frozen=True)
class Note:
    code: str
    conclusion: str
    reason: str


@dataclass(frozen=True)
class Review:
    audit_id: str
    model: str
    notes: tuple[Note, ...]

    def by_code(self):
        return {n.code: n for n in self.notes}


def validate_review(audit: Audit, identifier, model, notes) -> Review:
    """检查每个板号都有明确意见。错误和差异保持独立，即使 AI 判断相反也不会被覆盖。"""
    if identifier != audit_id(audit):
        raise ValueError("复核对象已变化，请重新读取实际 DWG 和 DXF。")
    model = _clean(model, "复核模型", 96)
    if not isinstance(notes, list) or len(notes) != len(audit.items) or not notes:
        raise ValueError(f"请对全部 {len(audit.items)} 个板号逐项返回意见。")
    remaining = {i.code for i in audit.items}
    result = []
    for raw in notes:
        if not isinstance(raw, dict) or raw.keys() != {"code", "conclusion", "reason"}:
            raise ValueError("每条意见只需填写 code、conclusion 和 reason。")
        code = raw["code"]
        if not isinstance(code, str) or code not in remaining:
            raise ValueError("意见含重复或未知的板号。")
        remaining.remove(code)
        if raw["conclusion"] not in ("一致", "差异", "需复核"):
            raise ValueError("复核意见应为一致、差异或需复核。")
        reason = _clean(raw["reason"], "复核理由", 260)
        result.append(Note(code, raw["conclusion"], reason))
    return Review(identifier, model, tuple(sorted(result, key=lambda n: n.code)))


def evidence(audit: Audit, offset=0, limit=25, *, differences_only=False):
    """只提供核验所需的板号、板名、三边、件数与句柄，无客户资料或原图字节。"""
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 80:
        raise ValueError("请使用非负偏移量和 1 至 80 的每页行数。")
    source = audit.differences if differences_only else audit.items

    def describe(p: Measure | None):
        if not p:
            return None
        return {**asdict(p), "handles": list(p.handles[:12]), "handle_count": len(p.handles)}

    rows = [
        {
            "code": r.code,
            "dxf": describe(r.left),
            "dwg": describe(r.right),
            "difference_fields": list(r.fields),
        }
        for r in source[offset : offset + limit]
    ]
    return {
        "audit_id": audit_id(audit),
        "unit": "mm",
        "tolerance": TOLERANCE,
        "offset": offset,
        "rows": rows,
        "total": len(source),
        "summary": audit.summary(),
        "errors": audit.errors[:40],
        "error_count": len(audit.errors),
    }
