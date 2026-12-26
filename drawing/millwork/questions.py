# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把需求检查的缺项归到对应构件。生成发问和可粘贴的答复格式，无默认尺寸。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .brief import Brief
from .fields import INDEX, PROJECT, WALLS, Field

_SHAPE = re.compile(r"([a-z]+)(?:\[(\d+)])?\.([a-z_]+)")
_CONTEXT = {
    "project": [
        ({"measurement"}, "请区分方案尺寸和现场复尺。"),
        ({"stock_width", "stock_length"}, "原板指采购板材的整板规格。"),
    ],
    "walls": [({"clear_depth"}, "从墙面量到前方最近的固定障碍物。")],
    "cladding": [
        ({"width", "height", "x", "z"}, "以整个护墙区域的左下角定位，宽度含分缝。"),
        ({"pieces", "gap"}, "按竖向等宽分格，分缝取相邻两格间的净距。"),
    ],
    "casings": [
        ({"width", "height", "x", "depth"}, "毛洞从完成地面起算，墙厚按完成厚度量。"),
        ({"trim", "trim_thickness", "faces"}, "套线指门洞外侧的装饰线条。"),
    ],
    "cabinets": [
        ({"width", "height", "depth"}, "外廓含门板和背板。"),
        ({"hinge"}, "首扇从左起。无门时铰链选无。"),
        ({"doors"}, "没有门板时填 0。"),
        ({"dividers", "shelves"}, "竖隔板按整柜计，层板按每格计。"),
    ],
    "obstacles": [({"width", "height", "margin"}, "填开关、插座或管线的外包矩形，净距另计。")],
}


@dataclass(frozen=True)
class Question:
    target: str
    ask: str
    reply: str = ""
    level: str = "缺项"


def _description(f: Field):
    if f.choices:
        return f.title + "（" + " / ".join(f.choices) + "）"
    if f.kind == "mm":
        return f.title + "（mm）"
    if f.kind == "count":
        return f.title + "（整数）"
    return f.title


def _ask(section, code, position, fields, exists=True):
    title = section.title
    suffix = ""
    fill = True
    if section is not PROJECT:
        if code:
            title += " " + code
        elif exists:
            title += f" 第 {position + 1} 行"
            suffix = " 请先在原表填好编号，再按编号补充其余内容。"
            fill = False
    content = "、".join(_description(f) for f in fields)
    keys = {f.key for f in fields}
    hint = "".join(t for relevant, t in _CONTEXT[section.key] if relevant & keys)
    subject = title.replace("墙面定位 ", "墙面 ")
    ask = f"{subject}，请确认{content}。{hint}" + suffix
    reply = "，".join([title] + [f.title + " 待填写" for f in fields]) if fill else ""
    return Question(title, ask, reply)


def questions(brief: Brief, payload=None) -> list[Question]:
    """每条提问针对一个对象。只列待确认项，避免复述公司、客户和沟通原文。"""
    groups = {}
    extras = []
    source = payload if payload is not None else brief.data
    for issue in sorted(brief.issues, key=lambda i: i.level == "提示"):
        if issue.field == "walls":
            extras.append(_ask(WALLS, "", 0, WALLS.fields, False))
            continue
        if issue.field == "components":
            extras.append(
                Question(
                    "木作范围",
                    "需要护墙板、门套、柜体中的哪些项目？请分别给出所在墙号和构件编号，再确认各项尺寸与做法。",
                )
            )
            continue
        m = _SHAPE.fullmatch(issue.field)
        if m and issue.level in {"缺项", "格式"} and m[1] in INDEX:
            s = INDEX[m[1]]
            if m[3] in s.names():
                i = int(m[2] or 0)
                groups.setdefault((s, i), []).append(s.fields[s.names().index(m[3])])
                continue
        extras.append(Question(issue.field, issue.message, level=issue.level))
    prompts = []
    for (section, index), fields in groups.items():
        code = ""
        rows = source.get(section.key, [])
        if section is not PROJECT and index < len(rows):
            candidate = str(rows[index].get("id", "")).strip().upper()
            if re.fullmatch(r"[A-Z][A-Z0-9_-]{0,14}", candidate):
                code = candidate
        prompts.append(_ask(section, code, index, fields))
    return prompts + extras


def checklist(rows):
    return "\n\n".join(f"{i}. {q.ask}" for i, q in enumerate(rows, 1))
