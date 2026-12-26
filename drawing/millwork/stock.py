# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""矩形板件试排。所有位置以千分之一毫米整数计算，逐次直切，绝不拼接或缩料。"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum, auto

from .plan import Piece, Plan, fmt

SCALE = 1000


def _ticks(value):
    if type(value) not in (float, int) or not 0 <= value <= 1_000_000:
        raise ValueError("请用毫米填写非负数值。")
    n = Decimal(str(value)) * SCALE
    if n != n.to_integral_value():
        raise ValueError("试排参数最多保留 3 位小数。")
    return int(n)


@dataclass(frozen=True)
class StockOptions:
    kerf: float
    trim: float
    rotate_unknown: bool = False
    casing_boards: bool = False

    def __post_init__(self):
        for x in (self.kerf, self.trim):
            _ticks(x)
        if self.kerf > 50 or self.trim > 500:
            raise ValueError("试算范围为锯缝 0 至 50 mm，单边修边 0 至 500 mm。")
        if type(self.rotate_unknown) is not bool or type(self.casing_boards) is not bool:
            raise ValueError("请明确未指定纹理的转向许可与门套按板材估算的选项。")

    def can_turn(self, item):
        return item.grain == "不限" or self.rotate_unknown and item.grain == "未指定"


@dataclass(frozen=True)
class Blank:
    item: Piece
    serial: int

    @property
    def key(self):
        return self.item.code, self.serial

    @property
    def label(self):
        return f"{self.item.code}-{self.serial}"

    @property
    def batch(self):
        return self.item.material, self.item.measure.thickness


class _Cut(Enum):
    LARGEST_OFFCUT = auto()
    LONG_SIDE = auto()
    SHORT_REMAINDER = auto()

    def score(self, a, b):
        # 按当前候选留缝前的两侧余量评价可放位置。
        if self is _Cut.LONG_SIDE:
            return max(a, b), min(a, b)
        if self is _Cut.SHORT_REMAINDER:
            return a + b, min(a, b)
        return min(a, b), max(a, b)


@dataclass(frozen=True)
class Slot:
    x: int
    y: int
    w: int
    h: int

    @property
    def area(self):
        return self.w * self.h

    def fits(self, w, h):
        return w <= self.w and h <= self.h

    def split(self, w, h, gap, rule):
        """先横切或先纵切，分成互不重叠的余料。边缘恰好放满时不再扣缝。"""
        rw, rh = self.w - w - gap, self.h - h - gap
        if rule is _Cut.LONG_SIDE:
            vertical = self.w > self.h
        elif rule is _Cut.SHORT_REMAINDER:
            vertical = rw <= rh
        else:
            vertical = rw * self.h >= rh * self.w
        if rw > 0:
            yield Slot(self.x + w + gap, self.y, rw, self.h if vertical else h)
        if rh > 0:
            yield Slot(self.x, self.y + h + gap, w if vertical else self.w, rh)


@dataclass(frozen=True)
class Placed:
    blank: Blank
    box: Slot
    rotated: bool


@dataclass(frozen=True)
class Held:
    blank: Blank
    reason: str


@dataclass
class _OpenSheet:
    """排放时专用的可变工作表。完成后只交付不可变的定位记录。"""

    batch: tuple
    free: list[Slot]
    placements: list[Placed] = field(default_factory=list)

    def freeze(self):
        return Sheet(self.batch, tuple(self.free), tuple(self.placements))


@dataclass(frozen=True)
class Sheet:
    batch: tuple
    free: tuple[Slot, ...]
    placements: tuple[Placed, ...]

    @property
    def used(self):
        return sum(p.box.area for p in self.placements)

    @property
    def largest(self):
        return max(self.free, key=lambda p: p.area, default=None)


@dataclass(frozen=True)
class Trial:
    plan: Plan
    options: StockOptions
    sheets: tuple[Sheet, ...]
    held: tuple[Held, ...]
    with_review: bool

    @property
    def size(self):
        p = self.plan.project
        return _ticks(p["stock_length"]), _ticks(p["stock_width"])

    @property
    def net(self):
        w, h = self.size
        t = _ticks(self.options.trim)
        return Slot(t, t, w - 2 * t, h - 2 * t)

    @property
    def area(self):
        w, h = self.size
        return w * h

    @property
    def placed(self):
        return sum(len(s.placements) for s in self.sheets)

    @property
    def utilization(self):
        return sum(s.used for s in self.sheets) / (self.area * len(self.sheets)) if self.sheets else 0

    @property
    def caption(self):
        a, b = self.size
        return f"原板 {fmt(a / SCALE)} × {fmt(b / SCALE)} mm    锯缝 {fmt(self.options.kerf)} mm    单边修边 {fmt(self.options.trim)} mm"

    @property
    def assumptions(self):
        one = "未指定纹理可转向" if self.options.rotate_unknown else "未指定纹理锁向"
        two = "门套按板材试算" if self.options.casing_boards else "门套另核"
        three = "已带入 AI 意见" if self.with_review else "未带入 AI 意见"
        return "    ·    ".join((one, two, three))

    def overview(self):
        return dict(
            sheets=len(self.sheets),
            placed=self.placed,
            held=len(self.held),
            utilization=round(self.utilization, 6),
        )

    def verify(self):
        """按件回查材质、方向、尺寸、边界与锯缝。按 X 扫描邻近件，独立于排放过程。"""
        expected = {
            (item.code, i): item for item in self.plan.pieces for i in range(1, item.measure.quantity + 1)
        }
        seen = Counter()
        gap = _ticks(self.options.kerf)
        net = self.net
        for page in self.sheets:
            previous = []
            if not page.placements:
                raise ValueError("试排包含空原板。")
            for p in sorted(page.placements, key=lambda v: v.box.x):
                b = p.box
                item = p.blank.item
                seen[p.blank.key] += 1
                if item != expected.get(p.blank.key) or page.batch != p.blank.batch:
                    raise ValueError("材料、厚度或板号不一致。")
                w, h = map(_ticks, item.measure.size[:2])
                if p.rotated:
                    if not self.options.can_turn(item):
                        raise ValueError("定向纹理的板件不能旋转。")
                    w, h = h, w
                if (w, h) != (b.w, b.h) or min(w, h) <= 0:
                    raise ValueError("试排后的板件尺寸发生变化。")
                if b.x < net.x or b.y < net.y or b.x + w > net.x + net.w or b.y + h > net.y + net.h:
                    raise ValueError("试排超出净板边界。")
                previous = [a for a in previous if a.x + a.w + gap > b.x]
                if any(b.y < a.y + a.h + gap and a.y < b.y + h + gap for a in previous):
                    raise ValueError("试排出现重叠或锯缝不足。")
                previous.append(b)
        for held in self.held:
            if not held.reason or expected.get(held.blank.key) != held.blank.item:
                raise ValueError("待核件缺失来源或原因。")
            seen[held.blank.key] += 1
        if seen != Counter(expected.keys()) or len(expected) != self.plan.count:
            raise ValueError("试排有漏件或重复件。")


def _variants(item, opt):
    w, h = map(_ticks, item.measure.size[:2])
    yield w, h, False
    if w != h and opt.can_turn(item):
        yield h, w, True


def _pack(parts, net, gap, order, rule):
    """同批材料用两种顺序试排。优先利用已有余料，按规则选择空位。"""
    pages = []
    for blank, variants in sorted(parts, key=order, reverse=True):
        best = None
        for index, page in enumerate(pages):
            for i, slot in enumerate(page.free):
                for w, h, turn in variants:
                    if slot.fits(w, h):
                        a, b = slot.w - w, slot.h - h
                        rank = (*rule.score(a, b), turn, index, i, w, h)
                        if best is None or rank < best:
                            best = rank
        if best is None:
            page = _OpenSheet(blank.batch, [net])
            pages.append(page)
            w, h, turn = min(variants, key=lambda v: (min(net.w - v[0], net.h - v[1]), v[2]))
            index, i = len(pages) - 1, 0
        else:
            _, _, turn, index, i, w, h = best
        page = pages[index]
        slot = page.free.pop(i)
        page.placements.append(Placed(blank, Slot(slot.x, slot.y, w, h), turn))
        page.free.extend(slot.split(w, h, gap, rule))
    return pages


def _best(items, net, gap):
    def area(row):
        w, h, _ = row[1][0]
        return w * h, max(w, h)

    def longest(row):
        return area(row)[::-1]

    def grade(pages):
        return len(pages), -max((s.area for p in pages for s in p.free), default=0)

    # 面积只作停止条件，不能据此承诺理论张数可达。
    lower = (sum(area(row)[0] for row in items) + net.area - 1) // net.area
    orders = [area]
    if sorted(items, key=area) != sorted(items, key=longest):
        orders.append(longest)
    best = None
    for rule in _Cut:
        for order in orders:
            pages = _pack(items, net, gap, order, rule)
            if best is None or grade(pages) < grade(best):
                best = pages
            if len(best) == lower:
                return best
    return best


def simulate(plan: Plan, options: StockOptions, *, notes=None):
    """只计算，不改需求书、成品图或报价。输出区分明确放入的板件与未排原因。"""
    plan.brief.require()
    net = Trial(plan, options, (), (), False).net
    if min(net.w, net.h) <= 0:
        raise ValueError("双边修边占满原板，请减小修边量。")
    if notes is not None and set(notes) != {p.code for p in plan.pieces}:
        raise ValueError("复核意见未覆盖本次全部板号。")
    casings = {u.key for u in plan.units if u.section == "casings"}
    batches = defaultdict(list)
    held = []
    for item in plan.pieces:
        reasons = []
        if notes is not None and notes[item.code].conclusion != "一致":
            reasons.append("AI 建议复核")
        if item.owner in casings and not options.casing_boards:
            reasons.append("门套可能采用成品线条，另核材料")
        variants = [v for v in _variants(item, options) if net.fits(*v[:2])]
        if not variants:
            w, h = map(_ticks, item.measure.size[:2])
            if net.fits(h, w):
                reasons.append("仅转向后可放，需先核纹理")
            else:
                reasons.append(f"超净板 {fmt(net.w / SCALE)} × {fmt(net.h / SCALE)} mm，请核实换板或拼接")
        for i in range(1, item.measure.quantity + 1):
            row = Blank(item, i)
            if reasons:
                held.append(Held(row, "，".join(reasons)))
            else:
                batches[row.batch].append((row, variants))
    sheets = []
    for _, items in sorted(batches.items()):
        sheets.extend(s.freeze() for s in _best(items, net, _ticks(options.kerf)))
    trial = Trial(plan, options, tuple(sheets), tuple(held), notes is not None)
    trial.verify()
    return trial
