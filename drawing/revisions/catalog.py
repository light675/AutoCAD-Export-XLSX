# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对照已有 CAD 的图纸目录、材料和设备标注。逐条保留来源，不将目录折算为板件。"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass

from cad_tables import INDEX_COLUMNS, MATERIAL_COLUMNS

from .model import Change, Comparison

SECTIONS = ("图纸目录", "材料表", "设备尺寸参考")
FIELDS = (
    ("index", "图号", "图名", INDEX_COLUMNS[:-1]),
    ("materials", "材料编号", "材料名称", MATERIAL_COLUMNS[:-1]),
    ("references", "", "原始标注", ("原始标注", "布局", "图层")),
)
SCOPE = "仅对照目录、材料与设备文字。句柄和坐标供定位。未对照图形、图块、板件或原生表格。"


@dataclass(frozen=True)
class Entry:
    section: str
    line: int
    code: str
    name: str
    fields: tuple[tuple[str, str], ...]
    handle: str
    position: str

    @property
    def key(self):
        if self.code:
            return self.section, self.code.casefold()
        # 设备一般没有编号，单凭相同句柄不能证明是同一个设备。
        if self.handle and self.position:
            return self.section, dict(self.fields)["布局"], self.handle, self.position
        return None

    @property
    def identity(self):
        return self.section, self.fields

    @property
    def location(self):
        handle = f"句柄 #{self.handle}" if self.handle else ""
        return "   ".join(x for x in (f"{self.section} 第 {self.line} 条", handle, self.position) if x)

    def describe(self, changes=(), *, compact=False):
        values = dict(self.fields)
        keys = list(changes)
        if not keys or not compact:
            keys.extend(k for k in values if k not in keys and (not compact or k not in ("布局", "图层")))
        return "\n".join(
            ("● " if k in changes and not compact else "") + k + "    " + (values[k] or "—") for k in keys
        )

    def payload(self, details=True, *, evidence=False):
        result = {"section": self.section, "entry": self.line}
        if details:
            result["values"] = dict(self.fields)
            if evidence:
                result.update(handle=self.handle, position=self.position)
        return result


def extract_catalog(tables):
    for section, (source, code, name, columns) in zip(SECTIONS, FIELDS, strict=True):
        for n, row in enumerate(getattr(tables, source), 1):
            values = {k: str(v).strip() if v is not None else "" for k, v in row.items()}
            x, y = values.get("X"), values.get("Y")
            yield Entry(
                section,
                n,
                values.get(code, ""),
                values.get(name, ""),
                tuple((field, values.get(field, "")) for field in columns),
                values.get("文字Handle", ""),
                f"X {x}   Y {y}" if x and y else "",
            )


def summary(data):
    total = {}
    for name in SECTIONS:
        rows = [r for r in data.changes if r.current.section == name]
        if rows:
            total[name] = {
                "before": sum(r.old is not None for r in rows),
                "after": sum(r.new is not None for r in rows),
                "counts": dict(Counter(r.status for r in rows)),
            }
    return total


def _partition(before, after):
    # 一对一消去相同内容，不将重复记录合为一行。优先保持同一来源位置。
    right = defaultdict(deque)
    located = defaultdict(deque)
    for x in after:
        right[x.identity].append(x)
        located[x.identity, x.handle, x.position].append(x)
    used = set()
    paired = []
    remaining = list(before)
    for source, key in (
        (located, lambda e: (e.identity, e.handle, e.position)),
        (right, lambda e: e.identity),
    ):
        pending = []
        for old in remaining:
            pool = source.get(key(old))
            while pool and pool[0] in used:
                pool.popleft()
            if not pool:
                pending.append(old)
                continue
            new = pool.popleft()
            used.add(new)
            reason = "逐字段相同"
            if (old.handle, old.position) != (new.handle, new.position):
                reason += "，定位信息不同"
            paired.append(Change("一致", old, new, (), reason))
        remaining = pending
    return paired, remaining, [e for e in after if e not in used]


def compare_catalog(before, after):
    if not before.catalog or not after.catalog:
        raise ValueError(
            "两侧比较范围不同。有板件时请勾选「只比目录」并选择两份含目录、材料或设备标注的 CAD 文件。"
        )
    a, b = before.catalog, after.catalog
    rows, left, right = _partition(a, b)
    # 只有原始两侧各唯一才推断改动。相同重复项被消去后，余项也不能随意配对。
    ca, cb = Counter(x.key for x in a), Counter(x.key for x in b)
    available = {x.key: x for x in right if x.key and ca[x.key] == cb[x.key] == 1}
    matched = set()
    for old in left:
        new = available.get(old.key)
        if new:
            matched.add(new)
            change = tuple(k for k, v in old.fields if dict(new.fields)[k] != v)
            basis = "两版编号各自唯一" if old.code else "同布局、句柄和坐标的设备文字，请核对位置"
            rows.append(Change("变更", old, new, change, basis))
        elif not old.code or cb[old.key]:
            rows.append(Change("待配对", old, None, (), "旧版编号重复或缺失，请核对原文和位置。"))
        else:
            rows.append(Change("减少", old, None, (), "仅见于旧版，请检查改号、漏读或过滤范围。"))
    for new in right:
        if new in matched:
            continue
        if not new.code or ca[new.key]:
            rows.append(Change("待配对", None, new, (), "新版编号重复或缺失，请核对原文和位置。"))
        else:
            rows.append(Change("新增", None, new, (), "仅见于新版，请检查改号、漏读或过滤范围。"))
    rows.sort(
        key=lambda c: (c.status == "一致", SECTIONS.index(c.current.section), c.current.line, c.old is None)
    )
    warnings = [
        SCOPE,
        "图号和材料编号按类别配对。无编号设备有改动时，仅在布局、句柄和坐标同时对应且唯一时配对。",
    ]
    if before.digest == after.digest:
        warnings.append("两份文件内容完全相同，请核对选择。")
    if any(c.status == "待配对" for c in rows):
        warnings.append("待配对的记录按两侧分别列出，请勿将其计作增减。")
    if any(c.reason.endswith("定位信息不同") for c in rows):
        warnings.append("存在内容不变但定位信息不同的记录，请按实际图纸核对位置。")
    warnings.extend([*("旧版 · " + s for s in before.warnings), *("新版 · " + s for s in after.warnings)])
    return Comparison(before, after, rows, warnings)
