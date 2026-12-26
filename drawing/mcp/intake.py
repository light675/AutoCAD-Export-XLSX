# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""MCP 对话预览与分页。仅使用本次用户文字，不读取工作区也不连接外部服务。"""

from __future__ import annotations

import json
from dataclasses import asdict

from drawing.ai_transport import ProviderError
from drawing.millwork.brief import Issue
from drawing.millwork.interview import checked_notes, local_notes
from drawing.millwork.plan import plan_house
from drawing.millwork.questions import questions


def _page(offset, limit):
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 80:
        raise ValueError("请从非负页位置开始，每页取 1 至 80 行。")


def brief_summary(plan, payload, *, offset=0, limit=40, private=False, include=False):
    """限制返回长度。写出草稿后仍能让客户端收到目录和后续问题。"""
    _page(offset, limit)
    out = plan.summary()
    issues = out["issues"]
    subset = issues[offset : offset + limit]
    out.update(issue_count=len(issues), offset=offset, more=offset + len(subset) < len(issues))
    if private:
        out["issues"] = [dict(level=i["level"], field=i["field"]) for i in subset]
        return out
    out["issues"] = subset
    prompts = questions(plan.brief, payload)
    out["question_count"] = len(prompts)
    out["next_questions"] = [asdict(q) for q in prompts[:5]]
    if include:
        if len(json.dumps(payload, ensure_ascii=False).encode("utf8")) <= 110 * 1024:
            out["brief"] = payload
        else:
            out["brief_omitted"] = "原始需求书较大，请在桌面核对或按房间拆分。"
    return out


def register_intake(expose):
    @expose("从原话预览需求书")
    def preview_brief_text(
        text: str, items: list[dict] | None = None, offset: int = 0, limit: int = 40
    ) -> dict:
        """仅预览文字，不落盘。省略 items 用离线规则。AI 可传 section、row、field、value、line 五个键的候选，按非空行从 1 起编号。value 用原话字符串。"""
        _page(offset, limit)
        try:
            notes = local_notes(text) if items is None else checked_notes(text, {"items": items})
        except ProviderError as exc:
            raise ValueError("文字或候选太多，请按房间分批核对。") from exc
        draft = notes.draft()
        plan = plan_house(draft)
        missing = notes.omissions(draft)
        if missing:
            plan.brief.issues[:0] = [
                Issue(label, f"{label}没有进入草稿。是否保留？请确认范围后再补齐资料或明确排除。")
                for label in missing
            ]
        page = []
        for i, f in enumerate(notes.facts[offset : offset + limit], offset):
            page.append(
                dict(
                    index=i,
                    section=f.section,
                    row=f.row,
                    field=f.field,
                    value=f.value,
                    line=f.line,
                    caution=f.caution,
                    source=f.source,
                )
            )
        return {
            "mode": "offline" if items is None else "checked_candidates",
            "draft": draft,
            "check": brief_summary(plan, draft, limit=10),
            "omitted_count": len(missing),
            "omitted_objects": missing[:80],
            "rows": page,
            "total": len(notes.facts),
            "offset": offset,
            "more": offset + len(page) < len(notes.facts),
            "rejected": notes.rejected,
            "unparsed_count": len(notes.unparsed),
            "unparsed": [v[:200] for v in notes.unparsed[:12]],
            "action": (
                "有原话中的编号未进入草稿。先向使用者确认是否保留这些对象，再整理原话。不要直接试画。"
                if missing
                else "草稿只含没有待核标记的候选，尺寸单位为 mm。请核对构件、缺漏和来源，确认后再用 write_brief 保存。"
            ),
        }
