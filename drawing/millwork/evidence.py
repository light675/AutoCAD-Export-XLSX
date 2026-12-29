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
    # 审核意见绑定两份文件的指纹和逐件实测数据。单独的图面检查不改变板号意见的适用版本。
    data = asdict(audit)
    data.pop("views", None)
    return hashlib.sha256(
        json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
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

    def payload(self):
        """交给复测或 JSON 写入时统一使用数组，避免 asdict 保留元组导致复测失败。"""
        return {"audit_id": self.audit_id, "model": self.model, "notes": [asdict(n) for n in self.notes]}

    def by_code(self):
        return {n.code: n for n in self.notes}

    def lines(self, audit: Audit):
        """同一套冲突判定用于弹窗、表格与汇总。AI 选择待核与明确冲突分别标记。"""
        notes = self.by_code()
        basis = measurements_for_review(audit)
        for row in audit.items:
            n = notes[row.code]
            result = "差异" if row.fields else "一致"
            state = (
                "需复核" if n.conclusion == "需复核" else ("结论冲突" if n.conclusion != result else "相符")
            )
            yield row.code, result, n.conclusion, n.reason, basis[row.code], state

    def summary(self, audit: Audit):
        return {
            "AI意见": len(self.notes),
            "AI待核": sum(n.conclusion != "一致" for n in self.notes),
            "结论冲突": sum(r[-1] == "结论冲突" for r in self.lines(audit)),
        }


def checked_feedback(audit: Audit, data) -> Review:
    if not isinstance(data, dict) or data.keys() != {"audit_id", "model", "notes"}:
        raise ValueError("请提供核验标识、模型与逐条意见。")
    return validate_review(audit, data["audit_id"], data["model"], data["notes"])


def read_feedback(path):
    from pathlib import Path

    from drawing.contracts.codec import decode

    file = Path(path)
    if file.is_symlink() or file.is_junction() or not file.is_file() or file.suffix.lower() != ".json":
        raise ValueError("请选择 MCP 生成的 AI复核意见.json。")
    if file.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("复核文件超过 8 MiB，请检查文件。")
    return decode(file.read_bytes().removeprefix(b"\xef\xbb\xbf"))


def validate_notes(audit: Audit, identifier, model, notes, *, partial=False) -> Review:
    """批次与最终报告执行相同的标识、字段、结论和理由校验。"""
    if identifier != audit_id(audit):
        raise ValueError("复核对象已变化，请重新读取实际 DWG 和 DXF。")
    model = _clean(model, "复核模型", 96)
    if not isinstance(notes, list) or (not partial and len(notes) != len(audit.items)) or not notes:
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


def validate_review(audit: Audit, identifier, model, notes) -> Review:
    """完整复核必须覆盖每个板号。模型判断不会改写原始差异。"""
    return validate_notes(audit, identifier, model, notes)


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


def measurements_for_review(audit: Audit) -> dict[str, str]:
    """提取程序实测的一对数字或差异依据，单列供人工检查模型推断。"""
    from .solids import _at_positions

    def spec(m):
        if not m:
            return "缺失或不唯一"
        return (
            m.name
            + " "
            + " × ".join(f"{q:.3f}".rstrip("0").rstrip(".") for q in m.size)
            + f" mm，{m.quantity} 件"
        )

    def vector(v):
        return " / ".join(f"{n:.3f}".rstrip("0").rstrip(".") for n in v)

    before, after = [s.model.groups() if s.model else {} for s in (audit.formulas, audit.measurements)]
    out = {}
    for r in audit.items:
        left = before.get(r.code, [])
        right = after.get(r.code, [])
        if r.fields:
            summary = ["、".join(r.fields), f"DXF    {spec(r.left)}", f"DWG    {spec(r.right)}"]
        else:
            summary = [spec(r.right)]
        if left or right:
            summary.append(f"柜体实体 {len(left)} → {len(right)} 件")
        if r.fields:
            for a, b in _at_positions(left, right, TOLERANCE):
                extra = []
                for field, title in (("center", "中心"), ("size", "三轴")):
                    old, new = getattr(a, field), getattr(b, field)
                    if any(abs(x - y) > TOLERANCE + 1e-8 for x, y in zip(old, new)):
                        extra.append(f"{title} {vector(old)} → {vector(new)}")
                if a.hinge != b.hinge:
                    name = {"left": "左", "right": "右", "-": "无"}
                    extra.append("铰链 " + name[a.hinge] + " → " + name[b.hinge])
                if extra:
                    summary.append(f"实例 #{a.handle} → #{b.handle}")
                    summary.extend(extra)
                    break
        out[r.code] = "\n".join(summary)
    return out


def piece_evidence(audit: Audit, code: str, offset=0, limit=20):
    """给出每一块实际板的轮廓坐标和实体记录，供客户端独立重算与复查。"""
    if not isinstance(code, str) or code not in {row.code for row in audit.items}:
        raise ValueError("请传入本次核验中的板号。")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("请使用非负偏移量和 1 至 50 的每页行数。")

    def solids(reading):
        return [s for s in reading.model.solids if s.code == code] if reading.model else []

    groups = {
        "dwg_contours": [r for r in audit.measurements.contours if r.code == code],
        "dxf_solids": solids(audit.formulas),
        "dwg_solids": solids(audit.measurements),
    }
    return {
        "audit_id": audit_id(audit),
        "unit": "mm",
        "code": code,
        "offset": offset,
        "source": "AX-CUT 实测角点和挤出厚度，AX-3D 装配区的实体中心、三轴跨度和铰链方向。各列表独立分页。",
        "counts": {k: len(v) for k, v in groups.items()},
        "more": any(offset + limit < len(v) for v in groups.values()),
        **{k: [asdict(i) for i in v[offset : offset + limit]] for k, v in groups.items()},
    }
