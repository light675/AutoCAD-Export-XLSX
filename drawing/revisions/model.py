# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""图纸版次之间的板件对应关系。保留原始方向及重复次数，不参加计价。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from drawing.naming.source import checksum


@dataclass(frozen=True)
class Part:
    line: int
    location: str
    customer: str
    code: str
    name: str
    mm: tuple[float | None, ...]
    pieces: float | None
    unit: str
    price: float | None
    material: str
    process: str
    action: str
    reason: str
    handle: str
    layout: str
    title: str
    raw: str

    @property
    def dimensions(self):
        return " × ".join(f"{x:.12g}" if x is not None else "—" for x in self.mm)

    def location_text(self):
        return self.location or f"报价行 {self.line}"


@dataclass
class Document:
    path: Path
    digest: str
    parts: list[Part]
    warnings: list[str]

    def check(self):
        if checksum(self.path) != self.digest:
            raise ValueError("比较文件在读取后发生变化，请重新对照。")


@dataclass(frozen=True)
class Change:
    status: str
    old: Part | None
    new: Part | None
    fields: tuple[str, ...]
    reason: str

    @property
    def current(self) -> Part:
        return self.new or self.old


@dataclass
class Comparison:
    before: Document
    after: Document
    changes: list[Change]
    warnings: list[str]

    @property
    def counts(self):
        return Counter(row.status for row in self.changes)

    @property
    def changed(self):
        return [row for row in self.changes if row.status != "一致"]

    def check_current(self):
        self.before.check()
        self.after.check()
