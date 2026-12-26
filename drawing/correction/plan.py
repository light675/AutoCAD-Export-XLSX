# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可复核的逐项建议。尺寸与数量仅用于验证，不提供数值编辑。"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

from ezdxf.tools.text import plain_mtext

from cutlist_parser import FORMULA_RE, dimensions, extract_part_code, parse_block_cutlist, parse_qty
from drawing.naming.source import inspect_table
from drawing.naming.suggest import suggest
from drawing.naming.types import Item, checked_name, needs_name
from dxf_reader import PROCESS_LAYERS, layer_key

from .index import Entity, Index, read_index

STYLE = "统一乘号"
SPELL = "疑似错字"
NAME = "补标名称"
LABEL = "轮廓标签"
NAMING = (NAME, LABEL)
LABEL_LAYER = "REVIEW_PART_NAMES"
MULTIPLIER = re.compile(r"[*Xx✕✖∗×]")
WORDS = {"玄光": "玄关", "开光": "开关"}
NAME_ATTRIBUTES = {"NAME", "PART_NAME", "PARTNAME", "PART", "构件名称", "部件名称", "板件名称", "零件名称"}
EQUIPMENT = re.compile(r"(?:W|宽)\s*[:=]?\s*\d+.*?(?:D|深).*?(?:H|高)", re.I)
SKIP_CONTEXT = re.compile(r"设备尺寸|留孔|开槽|凹槽|龙骨|预留尺寸|开孔|沉口|灯带槽|工艺缝|公差|±|∅|φ", re.I)


@dataclass(frozen=True)
class Edit:
    key: str
    kind: str
    target: Entity
    original: str
    proposal: str
    reason: str
    spans: tuple[tuple[int, int], ...] = ()
    item: Item | None = None
    strength: float = 0.0
    orientation: int = 0
    text_height: float = 0.0

    @property
    def location(self):
        return f"{self.target.coord[0]:g}, {self.target.coord[1]:g}"


@dataclass
class Plan:
    source: Index
    edits: list[Edit]
    reference: Path | None = None
    evidence: Counter = field(default_factory=Counter)
    reference_digest: str = ""

    def by_key(self):
        return {e.key: e for e in self.edits}

    def summary(self):
        return dict(Counter(e.kind for e in self.edits))

    def names(self):
        return [e for e in self.edits if e.kind in NAMING]


def display(entity, text=None):
    if text is None:
        text = entity.text.value.decode("utf8")
    return plain_mtext(text) if entity.kind == "MTEXT" else text


def signature(entity, text=None):
    rows, unresolved = parse_block_cutlist(display(entity, text))
    return [(r["code"], r["L"], r["W"], r["T"], r["qty"], r["qty_src"], r["item_type"]) for r in rows], len(
        unresolved
    )


def safe_name(raw):
    name = checked_name(raw)
    if (
        len(name) > 36
        or extract_part_code(name)
        or any(c in name for c in "\\{}%<>;^~")
        or FORMULA_RE.search(name)
        or re.search(r"[0-9]\s*[*×Xx]\s*[0-9]", name)
    ):
        raise ValueError("CAD 名称最多 36 字，不可包含格式控制符、字段、额外编号、公式或尺寸。")
    return name


def _safe_formula(line, hit):
    if not hit["count"] and not hit["pieces"]:
        return None
    if hit["operator"] and MULTIPLIER.fullmatch(hit["operator"]) and not hit["unit"]:
        return None
    if (
        EQUIPMENT.search(line)
        or SKIP_CONTEXT.search(line)
        or line[: hit.start()].rstrip().endswith(("-", "~", "至", "±"))
        or re.match(r"^\s*(?:[=×xX*/+-]|[~至±])", line[hit.end() :])
    ):
        return None
    try:
        sizes = dimensions(hit)
        qty, _ = parse_qty(hit["count"], hit["pieces"])
    except ValueError:
        return None
    if (
        not 1 <= qty <= 10000
        or not float(qty).is_integer()
        or min(sizes) <= 0
        or max(sizes) > 20000
        or sizes[2] > 160
    ):
        return None
    return sizes, qty


def _spans(hit):
    for a, b in (("first", "second"), ("second", "third")):
        operators = list(MULTIPLIER.finditer(hit.string, hit.end(a), hit.start(b)))
        if len(operators) == 1 and operators[0].group() != "×":
            yield operators[0].span()


def _styles(entry, raw):
    offsets = []
    for hit in FORMULA_RE.finditer(raw):
        start = raw.rfind(r"\P", 0, hit.start())
        end = raw.find(r"\P", hit.end())
        local = raw[start + 2 if start >= 0 else 0 : end if end >= 0 else len(raw)]
        # 排除字体、堆叠分数、动态字段等格式控制序列内的类似内容。
        if re.search(r"\\[fFSTWHAQp][^;]*$", raw[: hit.start()]):
            continue
        area = FORMULA_RE.search(local)
        if not area or any(SKIP_CONTEXT.search(s) or EQUIPMENT.search(s) for s in (local, display(entry))):
            continue
        if not _safe_formula(raw, hit):
            continue
        offsets.extend(_spans(hit))
    if not offsets:
        return
    new = insert(raw, offsets, "×")
    before = signature(entry)
    if not before[0] or before[1] or before != signature(entry, new):
        return
    expected = sum(2 for _ in before[0])
    if len(offsets) > expected:
        return
    return Edit(
        "T-" + entry.handle,
        STYLE,
        entry,
        raw,
        "×",
        f"统一 {len(offsets)} 处分隔符，核对前后编号、长宽厚、数量和顺序。",
        tuple(offsets),
        strength=1.0,
    )


def insert(text, spans, replacement):
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def _from_text(entry, raw):
    if entry.kind == "ATTRIB":
        if entry.field_name.strip().upper() in NAME_ATTRIBUTES and needs_name(raw):
            item = Item("", "", 0, 0, layer=entry.layer, notes=entry.field_name)
            yield Edit(
                "N-" + entry.handle, NAME, entry, raw, "", "明确的部件名属性未填写。", ((0, len(raw)),), item
            )
        return
    if style := _styles(entry, raw):
        yield style
    for number, (word, fixed) in enumerate(WORDS.items()):
        found = tuple(m.span() for m in re.finditer(word, raw))
        if (
            found
            and word in display(entry)
            and signature(entry) == signature(entry, raw.replace(word, fixed))
        ):
            yield Edit(
                f"W-{entry.handle}-{number}",
                SPELL,
                entry,
                raw,
                fixed,
                f"“{word}”可能为“{fixed}”，请结合上下文确认。",
                found,
            )
    if not FORMULA_RE.search(raw):
        return
    rows, _ = parse_block_cutlist(display(entry))
    hits = list(FORMULA_RE.finditer(raw))
    # 只为原文与解析结果可逐条对应且确实缺名的行增加文字。
    if len(rows) != len(hits):
        return
    for n, (hit, row) in enumerate(zip(hits, rows), 1):
        if not needs_name(row["name"]):
            continue
        parsed = _safe_formula(raw, hit)
        if not parsed:
            continue
        sizes, qty = parsed
        if sizes != tuple(float(row[k]) for k in ("L", "W", "T")) or qty != row["qty"]:
            continue
        index = hit.start()
        start = index
        if row["name"]:
            match = re.search(re.escape(row["name"]) + r"\s*$", raw[:index])
            if not match:
                continue
            start = match.start()
        item = Item(
            "", "", 0, 0, code=row["code"], sizes=sizes, quantity=qty, notes=row["note"], layer=entry.layer
        )
        yield Edit(
            f"N-{entry.handle}-{n}",
            NAME,
            entry,
            raw,
            "",
            "尺寸标注前未识别到名称，需人确认。",
            ((start, index),),
            item,
        )


def _boxes(source, layers):
    if source.units != 4:
        source.skipped["图形单位未明确为毫米，未推断轮廓尺寸"] += 1
        return
    permitted = {layer_key(layer) for layer in layers}
    coords = sorted(
        (x, y)
        for owner, x, y in source.anchors
        if owner == source.model_owner or owner in source.model_inserts
    )
    xs = [v[0] for v in coords]
    shells = []
    bins = defaultdict(set)
    for entry in source.shapes:
        if layer_key(entry.layer) not in permitted:
            continue
        xx, yy = zip(*entry.ring)
        low, high = (min(xx), min(yy)), (max(xx), max(yy))
        size = (high[0] - low[0], high[1] - low[1])
        if min(size) < 25 or max(size) > 9000:
            continue
        area = (
            abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(entry.ring, entry.ring[1:] + entry.ring[:1])))
            / 2
        )
        if abs(size[0] * size[1] - area) > max(area * 1e-6, 0.01):
            continue
        if any(
            low[1] - 0.01 <= y <= high[1] + 0.01
            for _, y in coords[bisect_left(xs, low[0] - 0.01) : bisect_right(xs, high[0] + 0.01)]
        ):
            source.skipped["轮廓内已有文字"] += 1
            continue
        key = tuple(round(v, 3) for v in (*low, *high, entry.coord[2]))
        bins[key].add(entry.handle)
        shells.append((key, entry, size))
    for key, entry, size in shells:
        if len(bins[key]) != 1:
            source.skipped["同位置重复轮廓"] += 1
            continue
        length, breadth = sorted(size, reverse=True)
        item = Item("", "", 0, 0, sizes=(round(length, 4), round(breadth, 4), None), layer=entry.layer)
        desc = f"{size[0]:g} × {size[1]:g} mm，中心 ({entry.coord[0]:g}, {entry.coord[1]:g})"
        yield Edit(
            "L-" + entry.handle,
            LABEL,
            entry,
            desc,
            "",
            "加工图层中的闭合矩形没有文字锚点。仅增加不打印标签，请核对是否与其他图元重叠。",
            item=item,
            orientation=90 if size[1] > size[0] else 0,
            text_height=min(15, breadth * 0.23),
        )


def create(path: Path, reference: Path | None = None, layers=PROCESS_LAYERS):
    source = read_index(path)
    proposals = []
    for ent in source.texts:
        raw = ent.text.value.decode("utf8")
        proposals.extend(_from_text(ent, raw))
    proposals.extend(_boxes(source, layers))
    items = []
    for i, row in enumerate(proposals, 2):
        if row.item is not None:
            item = replace(row.item, key=f"S1R{i}", sheet="名称候选", row=i)
            proposals[i - 2] = replace(row, item=item)
            items.append(item)
    ref_digest = ""
    if reference:
        reference = Path(reference)
        ref = inspect_table(reference)
        ref_digest = ref.digest
        known = [r for r in ref.rows if not r.missing]
    else:
        known = []
    guesses, conflicts = suggest(items, known)
    edits = []
    for row in proposals:
        if row.item and (proposal := guesses.get(row.item.key)):
            try:
                name = safe_name(proposal.name)
                row = replace(
                    row,
                    proposal=name,
                    reason=row.reason + " " + proposal.reason,
                    strength=proposal.confidence,
                )
            except ValueError:
                pass
        elif row.item and row.item.key in conflicts:
            row = replace(row, reason=row.reason + " 有多个候选，请核对用途。")
        edits.append(row)
    if len({x.key for x in edits}) != len(edits):
        raise ValueError("校订标识冲突，已停止生成。")
    # 保存阶段只需要待改对象、层表和种子。清理全图索引以减小界面进程占用。
    source.anchors.clear()
    source.shapes.clear()
    source.texts.clear()
    source.model_inserts.clear()
    return Plan(
        source,
        edits,
        reference,
        Counter(reference=len(known), matches=len(guesses), conflicts=len(conflicts)),
        ref_digest,
    )
