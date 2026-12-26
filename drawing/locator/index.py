# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将本次识别结果和简化轮廓压缩给桌面窗口。没有用户可控的序列化对象或可执行内容。"""

from __future__ import annotations

import json
import math
import zlib
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property

from cutlist_parser import code_key, extract_part_code, normalize_text
from drawing.block_labels import describe, summary_label
from dxf_reader import MM_SCALE

from .linework import Linework

MAX_MARKS = 30_000
MAX_TEXT = 2_000_000
MAX_VERTICES = 100_000
MAX_BYTES = 6 * 1024 * 1024


def tag(text):
    return "".join(normalize_text(str(text or "")).casefold().split())


def _valid(x, y):
    return abs(x) < 1e12 and abs(y) < 1e12


def _codes(rows):
    aliases = defaultdict(set)
    for row in rows:
        code = row.get("部件编号")
        if code:
            aliases[(row["布局"], row["文字Handle"])].add(code)
    return aliases


def encode(selected, drawings, records, unit):
    """优先纳入图框和已解析的文字。超出预算时省略复杂底图，保留明细导出。"""
    code_index = _codes(records)
    important = {(r["布局"], r["文字Handle"]) for r in records}
    linework = Linework()
    remain = MAX_MARKS
    chars = MAX_TEXT
    vertices = MAX_VERTICES
    number = 0
    sheets = []
    for layout, drawing in zip(selected, drawings):
        marks = []
        partial = False
        for kind, shapes in (("图框", drawing.frames), ("板件", drawing.parts)):
            for shape in shapes:
                name = ""
                if kind == "图框":
                    number += 1
                    name = f"F{number:03d}"
                if remain <= 0 or len(shape.pts) > vertices or not all(_valid(x, y) for x, y in shape.pts):
                    partial = True
                    continue
                x, y = shape.center
                vertices -= len(shape.pts)
                line = f"{shape.max_side:.2f} × {shape.min_side:.2f} mm"
                poly = [[round(a, 4), round(b, 4)] for a, b in shape.pts]
                marks.append([kind, shape.handle, shape.layer, x, y, line, name, 0, 0, [], poly])
                remain -= 1
        texts = sorted(drawing.texts, key=lambda t: (drawing.layout, t.handle) not in important)
        for item in texts:
            if remain <= 0 or chars <= 0:
                partial = True
                break
            if not _valid(item.x, item.y):
                partial = True
                continue
            code = code_index.get((drawing.layout, item.handle), set())
            if not code and (parsed := extract_part_code(item.text)):
                code = {parsed}
            text = item.text[: min(4096, chars)]
            partial |= text != item.text
            chars -= len(text)
            h = item.height if 0 < item.height < 1e8 else 1
            angle = getattr(item, "angle", 0)
            angle = angle if math.isfinite(angle) else 0
            marks.append(
                [
                    "文字",
                    item.handle,
                    item.layer,
                    item.x,
                    item.y,
                    text,
                    "",
                    h,
                    angle,
                    sorted(code)[:64],
                    [],
                    item.alignment,
                ]
            )
            remain -= 1
        for block in drawing.blocks:
            if remain <= 0 or chars <= 0:
                partial = True
                break
            item = describe(block)
            if not item or not block.points:
                continue
            x, y = block.points[0]
            if not _valid(x, y):
                partial = True
                continue
            text = item.text[: min(4096, chars)]
            partial |= text != item.text
            chars -= len(text)
            h = block.height if 0 < block.height < 1e8 else 10
            codes = [item.code] if item.code else []
            marks.append(["图块", block.handle, block.layer, x, y, text, block.name, h, 0, codes, []])
            remain -= 1
        if not marks:
            continue
        try:
            paths = linework.read(layout, MM_SCALE[unit])
        except Exception:
            # 底图是可选视图，受损曲线不能中断报价导出。
            paths = []
            partial = True
        sheets.append([drawing.layout, marks, paths, partial or linework.incomplete])
    if not sheets:
        return b""
    for omit in (False, True):
        if omit:
            for sheet in sheets:
                sheet[2] = []
                sheet[3] = True
        data = json.dumps(sheets, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        compressed = zlib.compress(data, 2)
        if len(compressed) <= MAX_BYTES:
            return compressed
    return b""


@dataclass
class Mark:
    kind: str
    handle: str
    layer: str
    x: float
    y: float
    text: str
    name: str
    height: float
    angle: float
    codes: list[str]
    path: list
    alignment: int = 1

    @property
    def title(self):
        return "、".join(self.codes[:4]) or self.name or self.handle

    @property
    def label(self):
        return "   ".join(self.text.splitlines())

    @cached_property
    def search(self):
        return tag(" ".join((self.handle, self.layer, self.text, self.name, *self.codes)))

    @cached_property
    def simple(self):
        return tag(self.text)

    @cached_property
    def aliases(self):
        return frozenset(code_key(c) for c in self.codes)

    @property
    def bounds(self):
        if self.path:
            return extents(self.path)
        return self.x, self.y, self.x, self.y


def extents(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


@dataclass
class Sheet:
    name: str
    marks: list[Mark]
    paths: list
    limited: bool = False

    @cached_property
    def handles(self):
        lookup = defaultdict(list)
        for i, m in enumerate(self.marks):
            lookup[tag(m.handle)].append(i)
        return lookup

    def bounds(self, items=None):
        values = self.marks if items is None else (self.marks[i] for i in items)
        points = [p for m in values for p in (m.path or [(m.x, m.y)])]
        return extents(points)

    def frame_for(self, index):
        """优先最小包围图框，实际点在多边形内才视作命中。"""
        from export_factory_csv import point_in_poly

        selected = self.marks[index]
        for i, frame in enumerate(self.marks):
            if frame.kind == "图框" and (i == index or point_in_poly(selected.x, selected.y, frame.path)):
                return i
        return None


def decode(payload: bytes) -> list[Sheet]:
    items = json.loads(zlib.decompress(payload))
    return [Sheet(name, [Mark(*m) for m in marks], paths, limited) for name, marks, paths, limited in items]


def _value(row, *keys):
    return next((str(row[k]) for k in keys if row.get(k) is not None and str(row[k]).strip()), "")


def _handles(row, *keys):
    return {tag(s) for s in _value(row, *keys).replace("、", ",").split(",") if s.strip()}


@dataclass(frozen=True)
class Match:
    sheet: int
    indices: tuple[int, ...]
    reason: str


def locate(sheets: list[Sheet], row: dict) -> Match:
    """按可解释的优先级匹配。多个同编号保留全部候选，不取随机一个。"""
    wanted = tag(_value(row, "布局"))
    handles = _handles(row, "文字Handle", "示例Handle(最多5个)", "Handle", "句柄")
    frames = _handles(row, "图框Handle", "所属图框Handle", "关联图框Handle")
    if handles:
        direct = []
        for s, sheet in enumerate(sheets):
            if wanted and tag(sheet.name) != wanted:
                continue
            hits = tuple(sorted({i for h in handles for i in sheet.handles.get(h, ())}))
            if hits:
                direct.append((s, hits))
        if direct:
            note = "文字或轮廓句柄"
            if len(direct) > 1:
                note += f" · 共 {len(direct)} 个布局命中，先显示首个"
            return Match(*direct[0], note)
    target = _value(row, "部件编号", "编号", "对象/编号")
    frame = tag(_value(row, "图框ID", "图框") or target)
    code = code_key(target)
    phrase = tag(_value(row, "原始行", "原始标注", "原始内容", "文字内容", "名称/值"))
    block = _value(row, "图块名")
    problem = _value(row, "问题类型")
    if block or problem in ("同码不同名", "同名不同码"):
        label = summary_label(row)
        matches = []
        for s, sheet in enumerate(sheets):
            if wanted and tag(sheet.name) != wanted:
                continue
            for i, m in enumerate(sheet.marks):
                if m.kind != "图块":
                    continue
                if block:
                    if m.name != block or m.text != label.text:
                        continue
                    if label.category != "材料标注" and m.layer != row.get("出现图层"):
                        continue
                elif not m.text.startswith("材料标注\n") or target not in m.text.split("\n")[1:]:
                    continue
                matches.append((s, i))
        if matches:
            sheet = matches[0][0]
            return Match(
                sheet, tuple(i for s, i in matches if s == sheet), "汇总图块" if block else "冲突的材料标注"
            )
        return Match(
            next((i for i, s in enumerate(sheets) if tag(s.name) == wanted), 0),
            (),
            "未找到对应图块，可能已超出预览上限。",
        )
    try:
        px = float(_value(row, "X", "中心X", "示例中心X", "图框中心X"))
        py = float(_value(row, "Y", "中心Y", "示例中心Y", "图框中心Y"))
    except ValueError:
        px = py = None
    raw_frames = set(phrase.split("、")) if "、" in phrase else set()
    ranks = (
        "文字或轮廓句柄",
        "原文所列图框",
        "同图框原文",
        "编号与原文",
        "同编号",
        "原文",
        "关联图框",
        "坐标邻近",
    )
    choices = []
    for s, sheet in enumerate(sheets):
        if wanted and tag(sheet.name) != wanted:
            continue
        groups = defaultdict(list)
        frame_indices = {
            i
            for i, m in enumerate(sheet.marks)
            if m.kind == "图框" and (tag(m.handle) in frames or tag(m.name) == frame)
        }
        ranges = [sheet.marks[i].bounds for i in frame_indices]
        for i, m in enumerate(sheet.marks):
            inside = any(x1 <= m.x <= x2 and y1 <= m.y <= y2 for x1, y1, x2, y2 in ranges)
            fits = m.kind == "文字" and len(phrase) >= 3 and phrase in m.simple
            same = bool(code) and code in m.aliases
            if frames and m.kind != "图框" and tag(m.handle) in frames:
                groups[0].append(i)
            elif m.kind == "图框" and tag(m.name) in raw_frames:
                groups[1].append(i)
            elif fits and inside:
                groups[2].append(i)
            elif fits and same:
                groups[3].append(i)
            elif same:
                groups[4].append(i)
            elif fits:
                groups[5].append(i)
            elif i in frame_indices:
                groups[6].append(i)
            elif px is not None and math.hypot(px - m.x, py - m.y) <= max(0.5, min(50, m.height)):
                groups[7].append(i)
        if groups:
            rank = min(groups)
            choices.append((rank, s, tuple(groups[rank])))
    if not choices:
        preferred = next((s for s, sheet in enumerate(sheets) if tag(sheet.name) == wanted), 0)
        return Match(preferred, (), "未定位到唯一来源，可搜索图层、句柄、编号或原文。")
    rank, number, indices = min(choices)
    candidates = [v for v in choices if v[0] == rank]
    note = ranks[rank]
    if len(candidates) > 1:
        note += f" · 共 {len(candidates)} 个布局命中，先显示首个"
    return Match(number, indices, note)
