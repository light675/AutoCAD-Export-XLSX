# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从用户给出的已命名行建立内存近邻索引。仅做低优先级候选，文件结束后不持久化。"""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from .terms import terms
from .types import Item, Suggestion


class Neighbors:
    """按长边、短边、厚度的相对差异比较，忽略完全无关的尺寸和模糊标签。"""

    def __init__(self, reference: list[Item]):
        self.samples = defaultdict(list)
        self.total = 0
        for item in reference:
            dims = item.dimensions
            labels = terms(item.name)
            if not dims or len(labels) != 1 or labels[0] == "整柜":
                continue
            x, y, t = dims
            if x <= 0 or y <= 0 or t and t > 150:
                continue
            # 对数分箱，邻域跨度约为各边 ±20%。
            key = (round(math.log(x) * 4), round(math.log(y) * 4))
            self.samples[key].append((x, y, t, labels[0]))
            self.total += 1

    def predict(self, item: Item) -> Suggestion | None:
        dims = item.dimensions
        if self.total < 8 or not dims:
            return None
        x, y, t = dims
        if min(x, y) <= 0 or t and t > 150:
            return None
        a, b = round(math.log(x) * 4), round(math.log(y) * 4)
        distances = []
        for u in range(a - 1, a + 2):
            for v in range(b - 1, b + 2):
                for w, h, d, label in self.samples.get((u, v), ()):
                    if t and d and abs(t - d) > max(1.5, 0.12 * t):
                        continue
                    metric = math.hypot(math.log(x / w), math.log(y / h))
                    if metric > 0.23:
                        continue
                    if t and d:
                        metric += abs(math.log(t / d)) * 0.6
                    distances.append((metric, label))
        if len(distances) < 4:
            return None
        distances.sort(key=lambda x: x[0])
        # 不任意打破第九个邻居所在的等距组。
        limit = distances[min(8, len(distances) - 1)][0] + 1e-9
        weights = Counter()
        n = 0
        for dist, label in distances:
            if dist > limit:
                break
            weights[label] += 1 / (0.05 + dist)
            n += 1
        label, weight = weights.most_common(1)[0]
        purity = weight / sum(weights.values())
        if purity < 0.82:
            return None
        quality = min(0.79, 0.4 + purity * 0.38 - distances[0][0])
        return Suggestion(
            item.key,
            label,
            round(quality, 3),
            "本地近邻",
            f"参考表中有 {n} 条相近规格，按距离加权后约 {purity:.0%} 属于该类。仅凭尺寸无法确定用途。",
        )
