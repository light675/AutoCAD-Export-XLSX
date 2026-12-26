# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""与图像库、报表和界面均无关的 OCR 数据结构。坐标指向摆正后的整页。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

SCAN_SUFFIXES = frozenset({".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"})
Progress = Callable[[str], None]
MAX_PAGES = 100
MAX_SIDE = 6400
MAX_BOXES = 6000
MAX_TOTAL_BOXES = 60_000


@dataclass(frozen=True)
class ScanSettings:
    rotation: str = "auto"
    dpi: int = 220
    first: int = 1
    last: int | None = None
    tile: bool = True
    threshold: float = 0.85
    pdf_text: bool = True

    def validate(self):
        if type(self.pdf_text) is not bool or type(self.tile) is not bool:
            raise ValueError("分块识别和 PDF 文字优先设置应为布尔值。")
        if self.rotation not in {"auto", "0", "90", "180", "270"}:
            raise ValueError("旋转角度请选择自动、0°、90°、180° 或 270°。")
        if not 72 <= self.dpi <= 400:
            raise ValueError("渲染分辨率应为 72 至 400 dpi。")
        if self.first < 1 or self.last is not None and self.last < self.first:
            raise ValueError("页码从 1 开始，结束页应不小于起始页。")
        if not 0.0 <= self.threshold <= 1.0:
            raise ValueError("置信度范围为 0 至 1。")

    def pages(self, count: int) -> range:
        end = count if self.last is None else self.last
        if self.first > count or end > count:
            raise ValueError(f"选择的页码超出范围，文件共 {count} 页。")
        if end - self.first + 1 > MAX_PAGES:
            raise ValueError(f"单次最多识别 {MAX_PAGES} 页，请在设置里分段选择页码。")
        return range(self.first, end + 1)


@dataclass(frozen=True, slots=True)
class Word:
    """一个文字框。置信度为解码字符分数的均值，仅用于人工复核排序。"""

    text: str
    score: float
    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def cx(self):
        return (self.x1 + self.x2) / 2

    @property
    def cy(self):
        return (self.y1 + self.y2) / 2

    @property
    def width(self):
        return self.x2 - self.x1

    @property
    def height(self):
        return self.y2 - self.y1

    @property
    def box(self):
        return self.x1, self.y1, self.x2, self.y2


@dataclass
class ScanPage:
    number: int
    width: int
    height: int
    words: list[Word]
    rotation: int = 0
    deskew: float = 0.0
    warnings: list[str] = field(default_factory=list)
    preview: str = ""
    native: bool = False
    dividers: list[tuple[int, int, int]] | None = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"第 {self.number} 页"
