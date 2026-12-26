# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""保留重复数量的分轮匹配。先消去相同记录，再尝试唯一对应，多对多时停止推断。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from cutlist_parser import code_key, parse_block_cutlist
from cutlist_parser import comparison_text as text
from desktop_models import Project

from .model import Change, Comparison, Document
from .reader import load_document

COLUMNS = ("名称", "尺寸", "件数", "单位", "单价", "材料", "工艺", "处理")


@dataclass(frozen=True)
class Key:
    client: str
    code: str
    frame: str
    values: tuple

    @property
    def name(self):
        return self.values[0]

    @property
    def size(self):
        return self.values[1]

    @property
    def scope(self):
        # 无编号时用图框缩小范围。两个文件都没有图框时绝不按行序配对。
        return (self.client, self.code, self.frame if not self.code else "")


def _key(row, clients, use_frames):
    account = text(row.customer).casefold()
    customer = account or clients
    frame = (text(row.handle).upper().lstrip("0") or text(row.title)) if use_frames else ""
    return Key(
        customer,
        code_key(row.code),
        frame,
        (
            text(row.name),
            row.mm,
            row.pieces,
            row.unit,
            row.price,
            text(row.material),
            text(row.process),
            row.action,
        ),
    )


def _common(a, b):
    notes = [*("旧版 · " + w for w in a.warnings), *("新版 · " + w for w in b.warnings)]
    people = {text(p.customer).casefold() for doc in (a, b) for p in doc.parts if p.customer}
    if len(people) > 1:
        notes.append("存在多位客户，不同客户及未标客户的明细分别核对。")
    elif people and any(not row.customer for doc in (a, b) for row in doc.parts):
        notes.append("部分明细未标客户，暂按文件中唯一客户对照。请确认两份资料对应同一项目。")
    if a.digest == b.digest:
        notes.append("两份文件内容完全相同，请核对所选版本及工作表。")
    return (next(iter(people)) if len(people) == 1 else ""), notes


def _bucket(records, make_key):
    result = defaultdict(list)
    for i, key in records.items():
        if (bucket := make_key(key)) is not None:
            result[bucket].append(i)
    return result


def _pairs(left, right):
    """每个位置至多被消耗一次。重复相同行先按次数抵消，其余必须两侧各有一个。"""

    def rounds(getter, label, *, identical=False):
        first, second = _bucket(left, getter), _bucket(right, getter)
        for key, ids in first.items():
            peers = second.get(key)
            if not peers or not identical and (len(ids) != 1 or len(peers) != 1):
                continue
            for i, j in zip(ids, peers, strict=False):
                a, b = left.pop(i), right.pop(j)
                changed = tuple(col for col, x, y in zip(COLUMNS, a.values, b.values, strict=True) if x != y)
                yield i, j, changed, label

    yield from rounds(lambda k: (k.scope, k.frame, k.values), "同组相同明细", identical=True)
    yield from rounds(lambda k: (k.scope, k.values), "编号与明细完全相同", identical=True)
    yield from rounds(
        lambda k: (
            (k.scope, k.frame, k.name, k.size, k.values[2])
            if k.frame and (k.name or all(k.size[:2]))
            else None
        ),
        "同框、同名、同尺寸及件数",
    )
    yield from rounds(
        lambda k: (k.scope, k.name, k.size, k.values[2]) if k.name and all(k.size[:2]) else None,
        "同名、同尺寸及件数",
    )
    yield from rounds(
        lambda k: (k.scope, k.frame, k.name, k.size) if k.frame and k.name and all(k.size[:2]) else None,
        "同框、同名及同尺寸",
    )
    yield from rounds(
        lambda k: (k.scope, k.name, k.size) if k.name and all(k.size[:2]) else None, "同名且同尺寸"
    )
    yield from rounds(
        lambda k: (k.scope, k.frame, k.name) if k.frame and k.name else None, "同框、同名的唯一剩余项"
    )
    yield from rounds(lambda k: (k.scope, k.name) if k.code and k.name else None, "同号、同名的唯一剩余项")
    yield from rounds(
        lambda k: (
            (k.scope, k.frame, k.size, k.values[2]) if (k.frame or k.code) and all(k.size[:2]) else None
        ),
        "同尺寸及件数的唯一剩余项",
    )
    yield from rounds(
        lambda k: (k.scope, k.size) if k.code and all(k.size[:2]) else None, "同号、同尺寸的唯一剩余项"
    )


def _originals(doc, source):
    return {(k.scope, text(row.raw)) for k, row in zip(source.values(), doc.parts, strict=True) if row.raw}


def _extra(row, key, old_lines):
    # 尺寸组拆分会使清单增加行，原标注未必真的改过。
    if row.raw and (key.scope, text(row.raw)) in old_lines and len(parse_block_cutlist(row.raw)[0]) > 1:
        return "旧版已有同一行多组尺寸标注，可能是拆分方式变化，请对照原文。"
    return "仅在新版明细中找到。请核对图纸版本、漏读与重复位置。"


def compare(before: Document, after: Document):
    clients, notes = _common(before, after)
    frames = all(any(p.handle or p.title for p in doc.parts) for doc in (before, after))
    left = {i: _key(p, clients, frames) for i, p in enumerate(before.parts)}
    right = {i: _key(p, clients, frames) for i, p in enumerate(after.parts)}
    old_lines = _originals(before, left)
    rows = []
    for i, j, fields, reason in _pairs(left, right):
        old, new = before.parts[i], after.parts[j]
        if not new.code:
            reason += "（无编号，请复核位置）"
        rows.append(Change("变更" if fields else "一致", old, new, fields, reason))
    scopes = {v.scope for v in left.values()} & {v.scope for v in right.values()}
    for i, key in left.items():
        part = before.parts[i]
        if key.scope in scopes:
            rows.append(Change("待配对", part, None, (), "旧版剩余项，不能唯一对应。请按原文和图框核对。"))
        else:
            rows.append(Change("减少", part, None, (), "仅在旧版清单中找到。请检查版本、缺项和识别范围。"))
    for i, key in right.items():
        part = after.parts[i]
        if key.scope in scopes:
            rows.append(Change("待配对", None, part, (), "新版剩余项，不能唯一对应。请按原文和图框核对。"))
        else:
            rows.append(Change("新增", None, part, (), _extra(part, key, old_lines)))
    if scopes:
        notes.append("仍有同组剩余项无法唯一配对，未把它们推断为新增或删除。")
    if any(not row.current.code for row in rows):
        notes.append(
            "无编号明细按图框和已有内容对照，安装位置需人工复核。"
            if frames
            else "缺少可对应的图框。无编号明细只能按内容对照，安装位置需人工复核。"
        )
    rows.sort(key=lambda change: (change.status == "一致", change.current.line, change.old is None))
    return Comparison(before, after, rows, notes)


def compare_documents(
    before: Path, after: Path, project: Project | None = None, *, after_project: Project | None = None
):
    """读取两个独立来源。after_project 可用于指定第二个工作表、图层或扫描范围。"""
    left = load_document(before, project)
    right = load_document(after, after_project or project)
    result = compare(left, right)
    result.check_current()
    return result
