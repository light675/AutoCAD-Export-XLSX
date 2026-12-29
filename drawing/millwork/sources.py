# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""合并参考图、构件用料和本轮要求。只有相同编号、同一字段且相互一致的值才进入需求书。"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from drawing.ai_transport import ProviderError
from drawing.contracts.formats import MAX_FILE, TABLE
from drawing.dwg import _fingerprint
from drawing.scans.types import SCAN_SUFFIXES

from .brief import Issue, _read
from .fields import INDEX, template
from .interview import MAX_ITEMS, _lines, checked_notes, local_notes
from .knowledge import Knowledge
from .materials import material_facts
from .pictures import REFERENCE, picture
from .plan import Plan, plan_house
from .reference import Reference, read_reference
from .speech import fragments

_FIELDS = {s.key: {f.key: f for f in s.fields} for s in INDEX.values()}
_TYPES = {"cabinets", "cladding", "casings"}
_SUFFIXES = {"reference": REFERENCE, "materials": TABLE}
_FOLLOW = re.compile(
    r"(?:请|麻烦|就)?(?:帮我)?(?:按|照着?)(?:这张)?(?:参考图|图纸|图)(?:和(?:材料清单|用料表|清单))?"
    r"(?:做|试画|画|绘制)(?:一下|吧)?[。！!]?"
)
_SAME = re.compile(
    r"(?:材料|用料|板材)(?:按|照)(?:材料清单|用料表|清单)(?:来)?|(?:其余|其他)?(?:沿用|按)(?:已审核的)?(?:设计习惯|以往做法|我的习惯|平时的做法)(?:来|处理)?"
)
_DIGITS = str.maketrans("零一二三四五六七八九两", "01234567892")


def _plain_request(line):
    """只折叠完整的指代短句和明确的单字计数。保留附带条件、疑问及否定。"""
    parts = []
    for part in re.split("[，,；;。]", line):
        part = part.strip()
        if not part or _FOLLOW.fullmatch(part) or _SAME.fullmatch(part):
            continue
        part = re.sub(
            r"^(?:请|麻烦)?(?:帮我)?(?:按参考图|按图)?(?=做[零一二三四五六七八九两\d]+扇)", "", part
        )
        if re.fullmatch(
            r"(?:做|共)?[零一二三四五六七八九两]扇(?:柜门|门板|门)|每格(?:装|放|有)?[零一二三四五六七八九两](?:块|层)?(?:层板|搁板)|[零一二三四五六七八九两]块(?:竖隔板|中竖板)",
            part,
        ):
            part = part.translate(_DIGITS)
        part = re.sub(
            r"^(?:第一扇|首扇)(?:柜门|门)?(?:的)?(?:铰链|合页)(?:在|靠)?([左右])(?:侧|边)?$",
            r"首扇铰链\1",
            part,
        )
        parts.append(part)
    return "，".join(parts)


@dataclass(frozen=True)
class Evidence:
    section: str
    code: str
    field: str
    value: str | int | float
    source: str
    location: str
    caution: str = ""


@dataclass(frozen=True)
class DesignSources:
    plan: Plan
    design_id: str
    inputs: dict
    evidence: tuple[Evidence, ...]
    ignored_entities: int
    knowledge_id: str = ""
    visual: dict | None = None
    standards_only: bool = False

    def summary(self):
        return {
            "design_id": self.design_id,
            "inputs": self.inputs,
            "unit": "mm",
            "ignored_entities": self.ignored_entities,
            "evidence_count": len(self.evidence),
            "knowledge_id": self.knowledge_id,
            "applied": [asdict(f) for f in self.evidence if f.source == "knowledge"][:40],
            "applied_count": sum(f.source == "knowledge" for f in self.evidence),
            "visual": self.visual,
            "scope": self.visual["scope"]
            if self.visual
            else "仅核对模型空间的编号说明、命名外框和可见工作表。其他图元不作为尺寸依据，请核对遗漏。",
        }


def _input(path, role):
    if path.suffix.lower() not in _SUFFIXES[role]:
        raise ValueError("参考图请选择 CAD、图片或 PDF，材料清单请选择 CSV 或 XLSX。")
    if (
        not path.is_file()
        or path.is_symlink()
        or path.stat().st_nlink != 1
        or not 0 < path.stat().st_size <= MAX_FILE
    ):
        raise ValueError("请提供非空、无链接且每份不超过 32 MiB 的资料。")
    return {"name": path.name, "sha256": _fingerprint(path).hex()}


def check_inputs(inputs, resolve):
    """试画与正式出图都需复查同一对资料。文件名必须交回入口重新校验。"""
    if not resolve or not isinstance(inputs, dict) or inputs.keys() != _SUFFIXES.keys():
        raise ValueError("请在原工作区内核对参考图和材料清单后重新试画。")
    for role, suffixes in _SUFFIXES.items():
        try:
            item = inputs[role]
            if _input(resolve(item["name"], suffixes), role) != item:
                raise ValueError
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise ValueError("参考图或材料清单已变更或无法核对，请重新预览并试画。") from exc


class _Merge:
    def __init__(self):
        self.facts = []
        self.issues = []
        self.owners = {}

    def add(self, section, code, key, value, source, where, caution=""):
        if len(self.facts) >= 5 * MAX_ITEMS:
            raise ValueError("资料字段过多，请按房间分批核对。")
        if code and self.owners.setdefault(code, section) != section:
            if self.owners[code] is not None:
                self.issues.append(Issue(code, f"编号 {code} 对应多类对象，请分别编号。", "冲突"))
            self.owners[code] = None
            return
        self.facts.append(Evidence(section, code, key, value, source, where, caution))

    def material(self, section, code, key, raw, location):
        field = _FIELDS[section][key]
        try:
            value = _read(field, raw)
        except ValueError:
            value = None
        if value is None or re.search(r"待定|暂定|待确认|未确认|[?？]", raw):
            self.issues.append(
                Issue("materials." + key, f"{location} 请核实 {code} 的{field.title}。", "待核")
            )
            return
        self.add(section, code, key, value, "materials", location)

    def notes(self, notes, *, handle="", inferred_ids=()):
        source = "reference" if handle else "text"
        where = f"图元 {handle}" if handle else "本次要求"
        if notes.rejected or notes.unparsed:
            detail = notes.unparsed[0][:100] if notes.unparsed and not handle else ""
            self.issues.append(Issue(source, f"{where} 有未识别或缺少依据的内容，请核对。{detail}", "待核"))
        codes = {(f.section, f.row): f.value for f in notes.facts if f.field == "id"}
        included = {(key[0], val) for key, val in codes.items()}
        for section, code, line in notes.mentions:
            if (section, code) not in included:
                self.issues.append(Issue(code, f"{where} 第 {line} 行提到 {code}，请确认是否纳入。", "待核"))
        for fact in notes.facts:
            code = codes.get((fact.section, fact.row), "")
            if fact.field == "id" and (fact.line, code) in inferred_ids:
                continue
            location = where if handle else f"原话第 {fact.line} 行"
            if fact.section != "project" and not code:
                self.issues.append(Issue(source, f"{location} 请注明{fact.label}对应的编号。", "待核"))
                continue
            self.add(fact.section, code, fact.field, fact.value, source, location, fact.caution)

    def contextual_text(self, text):
        """只在编号明确或图中仅有一个木作构件时补上下文，不补尺寸或工艺。"""
        codes = [code for code, key in self.owners.items() if key in _TYPES]
        lines, inferred, ignored = [], set(), set()
        for number, line in enumerate(_lines(text), 1):
            line = _plain_request(line)
            if not line:
                # 保留占位，保证后续候选仍引用原来的非空行号。
                lines.append("项目")
                ignored.add(number)
                continue
            if not next(fragments(line)).section:
                prefix = re.match(r"([a-zA-Z][a-zA-Z0-9_-]{0,14})(?=[\s,，:：]|$)", line)
                code = prefix[1].upper() if prefix else codes[0] if len(codes) == 1 else ""
                if section := self.owners.get(code):
                    if not prefix:
                        inferred.add((number, code))
                    line = INDEX[section].title + " " + (line if prefix else f"{code}，{line}")
            lines.append(line)
        return "\n".join(lines), inferred, ignored

    def request(self, text, items):
        if items is None and _FOLLOW.fullmatch(text.strip()):
            return
        # 模型可能只返回同一行的部分字段。独立读取原话，不能让其他来源替模型掩盖漏报或冲突。
        contextual, inferred, ignored = self.contextual_text(text)
        checked = None
        if items is not None:
            if not isinstance(items, list) or len(items) > MAX_ITEMS:
                raise ValueError("候选字段过多或格式不符，请按房间拆分。")
            # 仅把原句中确实出现的单字计数转换回本机口径。原文、候选和行号仍原样绑定到 design_id。
            original = _lines(text)
            normalized = []
            for item in items:
                if isinstance(item, dict):
                    n, value = item.get("line"), item.get("value")
                    if (
                        type(n) is int
                        and 1 <= n <= len(original)
                        and item.get("field") in ("doors", "shelves", "dividers", "pieces")
                        and isinstance(value, str)
                        and len(value) == 1
                        and ord(value) in _DIGITS
                        and value in original[n - 1]
                    ):
                        item = dict(item, value=value.translate(_DIGITS))
                normalized.append(item)
            checked = checked_notes(contextual, {"items": normalized}, ignored_lines=ignored)
        try:
            self.notes(local_notes(contextual, checked=checked), inferred_ids=inferred)
        except ProviderError as exc:
            raise ValueError("候选字段过多或格式不符，请按房间拆分。") from exc
        if checked is not None:
            self.notes(checked, inferred_ids=inferred)
            self.facts = list(dict.fromkeys(self.facts))
            self.issues = list(dict.fromkeys(self.issues))

    def plan(self, knowledge=None):
        groups = defaultdict(list)
        for f in self.facts:
            groups[f.section, f.code, f.field].append(f)
        draft = template()
        rows = {}
        for (section, code, key), facts in groups.items():
            field = _FIELDS[section][key]
            values = {f.value for f in facts}
            caution = next((f.caution for f in facts if f.caution), "")
            if len(values) != 1 or caution:
                variants = list(dict.fromkeys(f"{f.location} 为 {f.value}" for f in facts))
                reason = "、".join(v[:110] for v in variants[:3])
                title = (code or "项目") + " 的" + field.title
                self.issues.append(
                    Issue(
                        f"{section}.{code}.{key}" if code else f"{section}.{key}",
                        f"{title}需确认。{reason}。{caution or '不同来源的值不一致'}，请核对后重新提供。",
                        "冲突" if len(values) > 1 else "待核",
                    )
                )
                continue
            if section == "project":
                draft["project"][key] = facts[0].value
            else:
                rows.setdefault((section, code), {})[key] = facts[0].value
        for (section, _), row in rows.items():
            draft[section].append(row)
        colors = {}
        if knowledge is not None:
            rooms = {w.get("id"): w.get("room", "") for w in draft["walls"] if w.get("id")}

            def apply(section, code, key, value, source, where):
                self.add(section, code, key, value, source, where)
                if section == "layers":
                    colors[key] = value
                else:
                    rows[section, code][key] = value

            for (section, code), row in rows.items():
                if section in _TYPES and row.get("id") == code:
                    knowledge.resolve(
                        section, row, rooms.get(row.get("wall"), ""), groups, apply, self.issues
                    )
            knowledge.resolve("layers", {}, "", groups, apply, self.issues)
        plan = plan_house(draft)
        plan.colors = colors
        plan.brief.issues[:0] = self.issues
        return plan


def preview_design_sources(
    reference, materials, text: str, *, items=None, knowledge: Knowledge | None = None
) -> DesignSources:
    """只读预览。items 仅解释原话，不允许模型为文件凭空补值。"""
    paths = {"reference": Path(reference), "materials": Path(materials)}
    _lines(text)
    inputs = {role: _input(p, role) for role, p in paths.items()}
    visual = None
    if paths["reference"].suffix.lower() in SCAN_SUFFIXES:
        visual = picture(paths["reference"], expected=inputs["reference"]["sha256"])
        ref = Reference()
        if visual["pages"] > 1:
            ref.problem("页码", "参考资料有多页，请把本次使用的单页另存为图片或 PDF 后再试画。")
    else:
        ref = read_reference(paths["reference"], inputs["reference"]["sha256"])
    merge = _Merge()
    merge.issues.extend(ref.issues)
    for line, handle in ref.lines:
        merge.notes(local_notes(line), handle=handle)
    merge.request(text, items)
    if visual:
        # 只给草稿添加名称与版本，不从图片推断实测状态或加工参数。
        for key, value in (("title", "参考图方案"), ("revision", "A01")):
            if not any(f.section == "project" and f.field == key for f in merge.facts):
                merge.add("project", "", key, value, "draft", "临时草稿标识")
    material_facts(paths["materials"], merge.owners, merge.material, merge.issues)
    plan = merge.plan(knowledge)
    if any(_input(p, role) != inputs[role] for role, p in paths.items()):
        raise ValueError("读取期间资料已变化，请重新预览。")
    binding = ["design-1", inputs, text, items, plan.brief.digest, [asdict(f) for f in merge.facts]]
    knowledge_id = knowledge.digest if knowledge is not None else ""
    if knowledge_id:
        binding.append(knowledge_id)
    raw = json.dumps(binding, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return DesignSources(
        plan,
        hashlib.sha256(raw.encode("utf8")).hexdigest(),
        inputs,
        tuple(merge.facts),
        ref.ignored,
        knowledge_id,
        visual,
        bool(knowledge and knowledge.standards_only),
    )
