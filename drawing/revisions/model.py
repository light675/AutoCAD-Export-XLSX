# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""图纸版次之间的板件对应关系。保留原始方向及重复次数，不参加计价。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from drawing.naming.source import checksum

if TYPE_CHECKING:
    from .catalog import Entry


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
    quantity_source: str = ""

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
    catalog: tuple[Entry, ...] = ()

    @property
    def count(self):
        return len(self.catalog) if self.catalog else len(self.parts)

    def check(self):
        if checksum(self.path) != self.digest:
            raise ValueError("比较文件在读取后发生变化，请重新对照。")


@dataclass(frozen=True)
class Change:
    status: str
    old: Part | Entry | None
    new: Part | Entry | None
    fields: tuple[str, ...]
    reason: str

    @property
    def action_changed(self):
        return (
            isinstance(self.old, Part) and isinstance(self.new, Part) and self.old.action != self.new.action
        )

    @property
    def current(self) -> Part | Entry:
        return self.new or self.old


@dataclass
class Comparison:
    before: Document
    after: Document
    changes: list[Change]
    warnings: list[str]

    @property
    def is_catalog(self):
        return bool(self.before.catalog)

    @property
    def scope(self):
        if not self.is_catalog:
            return {}
        from .catalog import summary

        return {"mode": "catalog", "sections": summary(self)}

    @property
    def counts(self):
        return Counter(row.status for row in self.changes)

    @property
    def changed(self):
        return [row for row in self.changes if row.status != "一致"]

    @property
    def action_changes(self):
        """保留整份对照表的对照号，不把增减和待配对推断为状态变化。"""
        return [(n, row) for n, row in enumerate(self.changes, 1) if row.action_changed]

    def numbered(self, *, include_same=False, actions_only=False):
        if actions_only and self.is_catalog:
            raise ValueError("目录与材料不参与计价，不能只看处理变化。")
        if actions_only and include_same:
            raise ValueError("只看处理变化和包含一致行不能同时启用。")
        if actions_only:
            return self.action_changes
        return [(i, c) for i, c in enumerate(self.changes, 1) if include_same or c.status != "一致"]

    @property
    def action_summary(self):
        if self.is_catalog:
            return {}
        before = sum(p.action == "计入" for p in self.before.parts)
        after = sum(p.action == "计入" for p in self.after.parts)
        changes = self.action_changes
        entered = sum(c.new.action == "计入" for _, c in changes)
        left = sum(c.old.action == "计入" for _, c in changes)
        return {
            "before_included": before,
            "after_included": after,
            "changed": len(changes),
            "entered": entered,
            "left": left,
            "other": len(changes) - entered - left,
        }

    def check_current(self):
        self.before.check()
        self.after.check()
