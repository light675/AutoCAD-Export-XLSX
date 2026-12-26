# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""名称建议和原表定位。行列采用 Excel 的 1 基编号。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

PLACEHOLDERS = {
    "",
    "-",
    "--",
    "—",
    "/",
    "?",
    "？",
    "未命名",
    "待补",
    "待补名",
    "待补名称",
    "待命名",
    "无名称",
    "名称待定",
    "未填写",
    "待填写",
    "unnamed",
    "n/a",
    "(空)",
}
MAX_TARGETS = 50000


def needs_name(value: str) -> bool:
    return unicodedata.normalize("NFKC", value).strip().casefold() in PLACEHOLDERS


def checked_name(text) -> str:
    if not isinstance(text, str):
        raise ValueError("名称必须为文字。")
    value = text.strip()
    if needs_name(value) or len(value) > 80:
        raise ValueError("请填写 1 至 80 字的有效部件名称。")
    normalized = unicodedata.normalize("NFKC", value)
    if normalized.lstrip().startswith(("=", "+", "-", "@")) or any(
        unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in value
    ):
        raise ValueError("名称含控制字符或可能被当作公式的前缀。")
    return value


@dataclass(frozen=True)
class Item:
    key: str
    sheet: str
    row: int
    name_column: int
    code: str = ""
    name: str = ""
    sizes: tuple[float | None, float | None, float | None] = (None, None, None)
    quantity: float | None = None
    raw: str = ""
    notes: str = ""
    layer: str = ""
    group: str = ""
    material: str = ""
    linked: tuple[tuple[str, int, int], ...] = ()
    paired_name: str = ""

    @property
    def missing(self):
        return needs_name(self.name)

    @property
    def size_text(self):
        return " × ".join("—" if x is None else f"{x:g}" for x in self.sizes)

    @property
    def dimensions(self):
        a, b, t = self.sizes
        if not a or not b:
            return None
        return tuple(round(v, 2) for v in sorted((a, b), reverse=True)) + (
            None if t is None else round(t, 2),
        )

    @property
    def clean_code(self):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", self.code).upper())


@dataclass(frozen=True)
class Header:
    sheet: str
    row: int
    data: int
    name_column: int
    append: bool


@dataclass(frozen=True)
class Suggestion:
    key: str
    name: str
    confidence: float
    method: str
    reason: str

    @property
    def reliable(self):
        return self.confidence >= 0.90 and self.method in ("原文标注", "部件标注", "同号同规格", "关联台账")
