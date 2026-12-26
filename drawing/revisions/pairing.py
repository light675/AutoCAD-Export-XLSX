# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""两个版本和同一张图中的不同图框共用的配对规则。只在一一对应时推断变更。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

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


def _bucket(records, make_key):
    result = defaultdict(list)
    for i, key in records.items():
        if (bucket := make_key(key)) is not None:
            result[bucket].append(i)
    return result


def pairs(left, right, columns=COLUMNS):
    """每个位置至多被消耗一次。重复相同行先按次数抵消，其余必须两侧各有一个。"""

    def rounds(getter, label, *, identical=False):
        first, second = _bucket(left, getter), _bucket(right, getter)
        for key, ids in first.items():
            peers = second.get(key)
            if not peers or not identical and (len(ids) != 1 or len(peers) != 1):
                continue
            for i, j in zip(ids, peers, strict=False):
                a, b = left.pop(i), right.pop(j)
                changed = tuple(col for col, x, y in zip(columns, a.values, b.values, strict=True) if x != y)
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
