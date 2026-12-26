# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""与 CAD、表格和显示无关的三维板件定义。输入姿态以板中心和局部三轴表达。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cached_property
from itertools import product

from .math3d import WORLD, ZERO, Basis, Vector, add, basis, dot, extrema, mul, sub, vector, world

MAX_PANELS = 5000
DEFAULT_GROUP = "柜体 01"
ROLES = {
    "auto": "自动识别",
    "side": "侧板",
    "divider": "竖隔板",
    "shelf": "层板",
    "top": "顶板",
    "bottom": "底板",
    "back": "背板",
    "door": "门板",
    "plinth": "踢脚板",
    "other": "其他板件",
}
KEYWORDS = {
    "door": ("门板", "柜门", "平开门", "door"),
    "back": ("背板", "后板", "后挡板", "back"),
    "shelf": ("层板", "横隔板", "搁板", "置物板", "shelf", "shelves"),
    "divider": ("竖隔板", "中立板", "中竖板", "中隔板", "竖板", "divider", "partition"),
    "side": ("侧板", "旁板", "侧立板", "左立板", "右立板", "山板", "side", "gable"),
    "plinth": ("踢脚", "地脚板", "plinth", "kick"),
    "bottom": ("底板", "下盖板", "底托", "bottom", "base panel"),
    "top": ("顶板", "上盖板", "顶盖", "top"),
}
# 二进制角点排列顺序为 x、y、z，符号由负到正。
FACES = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))


def infer_role(name: str) -> str:
    value = name.casefold().strip()
    for role, tokens in KEYWORDS.items():
        if any(key in value for key in tokens):
            return role
    return "other"


def _label(value, title):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{title}请填写 1 到 256 个字符。")
    if any(ord(c) < 32 for c in value):
        raise ValueError(f"{title}不能含控制字符。")
    return value.strip()


@dataclass(frozen=True)
class Bounds:
    low: Vector
    high: Vector

    def __post_init__(self):
        object.__setattr__(self, "low", vector(self.low, "外廓最小点"))
        object.__setattr__(self, "high", vector(self.high, "外廓最大点"))
        vector(sub(self.high, self.low), "柜体外廓尺寸", positive=True)

    @property
    def size(self):
        return sub(self.high, self.low)

    @property
    def center(self):
        return mul(add(self.low, self.high), 0.5)

    @property
    def corners(self):
        return tuple(product(*zip(self.low, self.high)))


@dataclass(frozen=True)
class Panel:
    code: str
    name: str
    center: Vector
    size: Vector
    rotation: Vector = ZERO
    group: str = DEFAULT_GROUP
    role: str = "auto"
    anchor: bool = False
    hinge: str = ""
    source: str = ""

    def __post_init__(self):
        for name, title in (("code", "板件编号"), ("name", "板件名称"), ("group", "柜号")):
            object.__setattr__(self, name, _label(getattr(self, name), title))
        object.__setattr__(self, "center", vector(self.center, "板件中心"))
        object.__setattr__(self, "size", vector(self.size, "板件三轴尺寸", positive=True))
        object.__setattr__(self, "rotation", vector(self.rotation, "板件旋转角"))
        if self.role not in ROLES:
            raise ValueError(f"{self.code} 的板件类别不受支持。")
        if self.hinge not in ("", "left", "right"):
            raise ValueError(f"{self.code} 的铰链位置应为 left、right 或留空。")
        if not isinstance(self.anchor, bool):
            raise ValueError("固定标记必须是布尔值。")
        if not isinstance(self.source, str) or len(self.source) > 2048:
            raise ValueError("板件来源应为文本。")

    @classmethod
    def from_min(cls, code, name, low, size, **kwargs):
        """以旋转前的左前下角和尺寸构造。旋转只改变姿态，不移动中心。"""
        dimensions = vector(size, "板件尺寸", positive=True)
        return cls(code, name, add(vector(low), mul(dimensions, 0.5)), dimensions, **kwargs)

    @property
    def kind(self):
        return infer_role(self.name) if self.role == "auto" else self.role

    @cached_property
    def axes(self) -> Basis:
        return basis(self.rotation)

    @cached_property
    def half(self) -> Vector:
        return mul(self.size, 0.5)

    @cached_property
    def corners(self):
        return tuple(
            add(self.center, world(self.axes, tuple(x * s for x, s in zip(self.half, sign))))
            for sign in product((-1, 1), repeat=3)
        )

    def radius(self, axis: Vector) -> float:
        return sum(r * abs(dot(v, axis)) for r, v in zip(self.half, self.axes))

    @cached_property
    def bounds(self) -> Bounds:
        radii = tuple(self.radius(d) for d in WORLD)
        return Bounds(sub(self.center, radii), add(self.center, radii))

    @property
    def horizontal(self) -> bool:
        axis = min(range(3), key=lambda i: self.size[i])
        return abs(self.axes[axis][2]) > 0.999

    @property
    def volume(self):
        return math.prod(self.size)


@dataclass
class Assembly:
    panels: list[Panel] = field(default_factory=list)
    limits: dict[str, Bounds] = field(default_factory=dict)
    origin: str = "板件坐标"
    notes: list[str] = field(default_factory=list)
    inferred: bool = False

    def groups(self) -> dict[str, list[Panel]]:
        result = {}
        for p in self.panels:
            result.setdefault(p.group, []).append(p)
        return result

    def validate(self):
        if not self.panels:
            raise ValueError("没有可检查的三维板件。请导入含空间坐标的板件或先按外廓建立模型。")
        if len(self.panels) > MAX_PANELS:
            raise ValueError(f"一次最多检查 {MAX_PANELS} 块板件，请按柜体拆分。")
        keys = set()
        for panel in self.panels:
            key = panel.group, panel.code
            if key in keys:
                raise ValueError(f"{panel.group} 内编号 {panel.code} 重复，请使用不同编号。")
            keys.add(key)
        if set(self.limits) - self.groups().keys():
            raise ValueError("柜体外廓未匹配到板件，请核对柜号。")
        if not isinstance(self.inferred, bool) or not isinstance(self.origin, str):
            raise ValueError("三维来源信息无效。")

    @property
    def bounds(self) -> Bounds:
        return Bounds(*extrema(v for p in self.panels for v in (p.bounds.low, p.bounds.high)))
