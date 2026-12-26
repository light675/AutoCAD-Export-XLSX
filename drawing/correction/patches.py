# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""编译审核后的最小改动。只改文字组值，新增标签时只增加一个不打印图层和 TEXT。"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import count

from .index import HEX, Index, Tag
from .plan import LABEL, LABEL_LAYER, NAME, NAMING, SPELL, STYLE, Plan, safe_name, signature


@dataclass(frozen=True)
class Patch:
    start: int
    old: bytes
    new: bytes
    note: str

    @property
    def end(self):
        return self.start + len(self.old)


@dataclass
class Compiled:
    changes: list[Patch] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)
    label_layer: str = ""
    expected: dict[str, str] = field(default_factory=dict)
    chosen: dict[str, str] = field(default_factory=dict)
    label_heights: dict[str, float] = field(default_factory=dict)


def _tag_patch(tag: Tag, new: bytes, note: str):
    if not tag or tag.end - tag.begin != len(tag.value):
        raise ValueError("字段位置不完整，不能保存。")
    return Patch(tag.begin, tag.value, new, note)


def replacement(edit, value):
    if edit.kind in NAMING:
        name = safe_name(value)
        return name + " " if edit.kind == NAME and edit.target.kind != "ATTRIB" else name
    if edit.kind == STYLE and value in ("x", "×"):
        return value
    if edit.kind == SPELL and value == edit.proposal:
        return value
    raise ValueError("不允许直接改写原文、数量或尺寸。")


def apply_to_entity(edits):
    """同一对象可有多个互不覆盖的编辑，先应用靠后的区间。"""
    original = edits[0][0].original
    entity = edits[0][0].target
    if original.encode("utf8") != entity.text.value:
        raise ValueError("记录中的文字与原件不一致。")
    changes = []
    for edit, value in edits:
        if edit.original != original or edit.target != entity:
            raise ValueError("多个变更不属于同一原始对象。")
        new = replacement(edit, value)
        changes.extend((i, j, new) for i, j in edit.spans)
    limit = len(original)
    result = original
    for start, end, new in sorted(changes, reverse=True):
        if not 0 <= start <= end <= limit:
            raise ValueError("所选建议有重叠，已停止保存。")
        result = result[:start] + new + result[end:]
        limit = start
    if len(result) > 250 or len(result.encode("utf8")) > 2048:
        raise ValueError(f"对象 {entity.handle} 的新文字超长，需在 CAD 中人工分行。")
    if signature(entity, original) != signature(entity, result):
        raise ValueError(f"对象 {entity.handle} 的编号、尺寸、件数或解析结构发生变化，已停止写入。")
    return result


def _pairs(index: Index, fields):
    payload = []
    for code, text in fields:
        value = str(text)
        if "\x00" in value or "\r" in value or "\n" in value:
            raise ValueError("新增组值包含非法分隔符。")
        payload.extend((f"{code:3d}".encode("ascii"), value.encode("utf8")))
    return index.newline.join(payload) + index.newline


def _new_layer(index, handle, name):
    fields = [
        (0, "LAYER"),
        (5, handle),
        (330, index.layer_owner),
        (100, "AcDbSymbolTableRecord"),
        (100, "AcDbLayerTableRecord"),
        (2, name),
        (70, 0),
        (62, 4),
        (6, "Continuous"),
        (290, 0),
        (370, -3),
    ]
    if HEX.fullmatch(index.plot_style.encode("ascii")):
        fields.append((390, index.plot_style))
    return _pairs(index, fields)


def _text(index, edit, handle, layer, value):
    entry = edit.target
    x, y, z = entry.coord
    length = edit.item.sizes[0]
    width = sum(1 if unicodedata.east_asian_width(c) in "FWA" else 0.64 for c in value)
    height = round(min(edit.text_height, length * 0.78 / max(width, 1)), 4)
    if height < 1.5:
        raise ValueError(f"轮廓 {entry.handle} 放不下该名称，请缩短或取消勾选。")
    fonts = [s for s in index.styles if re.search(r"宋体|中文|黑体|等线|仿宋", s)]
    style = next((s for s in fonts if not re.search(r"[\x00-\x1f<>|{}\\]", s)), None)
    style = style or next((s for s in index.styles if s.casefold() == "standard"), "Standard")
    fields = [
        (0, "TEXT"),
        (5, handle),
        (330, entry.owner),
        (100, "AcDbEntity"),
        (8, layer),
        (100, "AcDbText"),
        (10, x),
        (20, y),
        (30, z),
        (40, height),
        (1, value),
        (50, float(edit.orientation)),
        (7, style),
        (72, 1),
        (11, x),
        (21, y),
        (31, z),
        (100, "AcDbText"),
        (73, 2),
    ]
    half = (width * height * 0.60, height * 0.65)
    if edit.orientation == 90:
        half = half[::-1]
    return _pairs(index, fields), height, (x, y, z, *half)


def _label_changes(index, labels, result):
    if not index.seed or not index.layer_count or not index.layer_end or not index.entity_end:
        raise ValueError("缺少句柄种子或图层表，不能增添标签。")
    if (
        not HEX.fullmatch(index.seed.value.strip().upper())
        or index.handles[index.layer_owner] != 1
        or index.handles[index.model_owner] != 1
        or index.units != 4
    ):
        raise ValueError("图层表句柄、模型空间或坐标单位异常，未添加标注。")
    start = max(int(index.seed.value, 16), index.max_handle + 1)
    if start + len(labels) + 1 > 0xFFFFFFFFFFFFFFF:
        raise ValueError("图纸可用句柄不足。")
    seq = count(start)
    layer = LABEL_LAYER
    for number in range(2, 1000):
        if layer.casefold() not in index.layers:
            break
        layer = f"{LABEL_LAYER}_{number}"
    if layer.casefold() in index.layers:
        raise ValueError("无法分配独立的审阅图层。")
    result.label_layer = layer
    layer_id = f"{next(seq):X}"
    count_value = max(len(index.layers), int(index.layer_count.value)) + 1
    if count_value > 32767:
        raise ValueError("图层数量超限。")
    result.changes.extend(
        [
            _tag_patch(index.layer_count, str(count_value).encode("ascii"), "增加一层"),
            Patch(index.layer_end, b"", _new_layer(index, layer_id, layer), "新增不打印图层 " + layer),
        ]
    )
    payload = []
    occupied = []
    for edit, value in labels:
        handle = f"{next(seq):X}"
        piece, height, box = _text(index, edit, handle, layer, value)
        x, y, z, hx, hy = box
        for px, py, pz, phx, phy, ref in occupied:
            if abs(pz - z) < 0.1 and abs(px - x) < hx + phx and abs(py - y) < hy + phy:
                raise ValueError(f"新增标签 {ref} 和 {edit.target.handle} 相交，请至少取消其中一项。")
        occupied.append((*box, edit.target.handle))
        result.labels[edit.key] = handle
        result.label_heights[edit.key] = height
        payload.append(piece)
    result.changes.extend(
        [
            _tag_patch(index.seed, f"{next(seq):X}".encode("ascii"), "更新句柄种子"),
            Patch(index.entity_end, b"", b"".join(payload), f"新增 {len(labels)} 个独立文字对象"),
        ]
    )


def compile_plan(plan: Plan, chosen: dict[str, str]) -> Compiled:
    if not isinstance(chosen, dict) or not chosen:
        raise ValueError("请先勾选要采纳的改动。")
    index = plan.source
    by_key = plan.by_key()
    if set(chosen) - set(by_key):
        raise ValueError("审批中包含不属于本次预览的对象。")
    result = Compiled()
    updates = defaultdict(list)
    labels = []
    for key, value in chosen.items():
        edit = by_key[key]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"请先填写 {key} 的名称。")
        if index.handles[edit.target.handle] != 1:
            raise ValueError("目标对象句柄不唯一。")
        accepted = safe_name(value) if edit.kind in NAMING else value
        result.chosen[key] = accepted
        if edit.kind == LABEL:
            labels.append((edit, accepted))
        else:
            updates[edit.target.handle].append((edit, accepted))
    for handle, edits in updates.items():
        text = apply_to_entity(edits)
        tag = edits[0][0].target.text
        result.expected[handle] = text
        result.changes.append(_tag_patch(tag, text.encode("utf8"), "文字 " + handle))
    if labels:
        _label_changes(index, labels, result)
    cursor = 0
    result.changes.sort(key=lambda patch: patch.start)
    for patch in result.changes:
        if patch.start < cursor or patch.old == patch.new:
            raise ValueError("发现重叠或无效变更。")
        cursor = patch.end
    return result
