# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将后续沟通逐字段补入需求书。以编号关联，不依赖列表位置，也不自动删除构件。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass

from .brief import _read
from .fields import INDEX, MAX_ROWS, PROJECT, SECTIONS
from .form import _data


@dataclass(frozen=True)
class Change:
    section: str
    code: str
    field: str
    label: str
    before: str | float | int | None
    after: str | float | int
    action: str


@dataclass
class Proposal:
    original: dict
    locations: dict[str, tuple[str, int]]
    changes: tuple[Change, ...]

    def summary(self):
        return [dict(index=i, **asdict(change)) for i, change in enumerate(self.changes)]

    def apply(self, selected):
        """只应用被选中的字段。新构件只在采纳其至少一项改动时出现。"""
        if not isinstance(selected, (list, tuple, set)) or any(
            type(i) is not int or not 0 <= i < len(self.changes) for i in selected
        ):
            raise ValueError("请提供待采纳的有效改动行号。")
        out = deepcopy(self.original)
        locations = dict(self.locations)
        for i in sorted(set(selected)):
            change = self.changes[i]
            if change.section == PROJECT.key:
                record = out[PROJECT.key]
            else:
                items = out[change.section]
                if change.code not in locations:
                    if len(items) >= MAX_ROWS:
                        raise ValueError(f"每类最多 {MAX_ROWS} 行，请按房间分批。")
                    locations[change.code] = (change.section, len(items))
                    items.append({"id": change.code})
                record = items[locations[change.code][1]]
            record[change.field] = change.after
        return out


def _locations(data):
    result = {}
    for section in SECTIONS[1:]:
        for i, row in enumerate(data[section.key]):
            if not any(v is not None and str(v).strip() for v in row.values()):
                continue
            try:
                code = _read(next(f for f in section.fields if f.key == "id"), row.get("id"))
            except ValueError as exc:
                raise ValueError(f"{section.title}第 {i + 1} 条编号无效，请核对。") from exc
            if not code:
                raise ValueError(f"{section.title}第 {i + 1} 条缺编号，请补齐编号后再合并。")
            if code in result:
                raise ValueError(f"编号 {code} 出现多次，无法确定对应记录。")
            result[code] = (section.key, i)
    return result


def propose_changes(original, additions) -> Proposal:
    """预览补充或改动。以毫米等标准值审核，相同数据、空白值均不构成改动。"""
    current = deepcopy(_data(original))
    patch = _data(additions)
    locations = _locations(current)
    wanted = _locations(patch)
    candidates = [(PROJECT, "", current[PROJECT.key], patch[PROJECT.key])]
    for code, (key, index) in wanted.items():
        section = INDEX[key]
        if code in locations and locations[code][0] != key:
            raise ValueError(f"编号 {code} 已被其他类型占用，不能用于{section.title}。")
        old = current[key][locations[code][1]] if code in locations else {}
        candidates.append((section, code, old, patch[key][index]))
    changes = []
    for section, code, old, source in candidates:
        new_record = bool(code and code not in locations)
        start = len(changes)
        for f in section.fields:
            if f.key == "id" or f.key not in source:
                continue
            try:
                after = _read(f, source[f.key])
            except ValueError as exc:
                raise ValueError(f"{section.title} {code} {f.title}。{exc}") from exc
            if after is None:
                continue
            before = old.get(f.key)
            try:
                if _read(f, before) == after:
                    continue
            except ValueError:
                pass
            status = "新增" if new_record else "补填" if before in (None, "") else "改写"
            changes.append(Change(section.key, code, f.key, f.title, before, after, status))
        if new_record and len(changes) == start:
            changes.append(Change(section.key, code, "id", "编号", None, code, "新增"))
    return Proposal(current, locations, tuple(changes))
