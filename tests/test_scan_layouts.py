# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从打乱的文字框中恢复同页多栏，不共享表头、单位及缺失格。"""

from __future__ import annotations

import random
import unittest
from collections import Counter

from drawing.scans.rows import readings
from drawing.scans.types import Word


def row(values, left, top, h=30, centers=115):
    return [
        Word(value, 0.99, left + i * centers, top, left + i * centers + 76, top + h)
        for i, value in enumerate(values)
        if value
    ]


def table(prefix, x, y, dy=48, *, cm=False):
    entries = row(["编号", "名称", "长(cm)" if cm else "长", "宽", "厚", "件数"], x, y)
    for i in range(1, 9):
        entries += row(
            [prefix + str(i), "层板", str(i + 100), str(412 - i), "" if i == 4 else "18", str(i)],
            x,
            y + i * dy,
        )
    return entries


class MultiColumns(unittest.TestCase):
    def check_grid(self, words, columns):
        random.Random(599).shuffle(words)
        parsed = readings(words)
        self.assertEqual(Counter(words), Counter(word for entry in parsed for word in entry.words))
        rows = [r for item in parsed for r in item.rows]
        self.assertEqual(len(rows), len(columns) * 8)
        self.assertEqual(len({r["部件编号"] for r in rows}), len(rows))
        for item in rows:
            prefix, i = item["部件编号"]
            n = int(i)
            self.assertIn(prefix, columns)
            self.assertEqual(item["长(mm)"], str((100 + n) * (10 if prefix == "A" else 1)))
            self.assertEqual(item["宽(mm)"], str(412 - n))
            self.assertEqual(item["厚(mm)"], "" if n == 4 else "18")
            self.assertEqual(item["数量"], i)

    def test_synchronized_staggered_and_different_spacing(self):
        for dy, delta in [(48, 0), (48, 25), (39, 0), (61, 119)]:
            with self.subTest(dy=dy, offset=delta):
                data = table("A", 22, 20, cm=True) + table("B", 810, 20 + delta, dy)
                self.check_grid(data, "AB")

    def test_three_side_by_side(self):
        self.check_grid(table("A", 20, 20, cm=True) + table("B", 750, 20) + table("C", 1430, 20), "ABC")

    def test_different_headers(self):
        data = row(["编号", "名称", "长", "宽", "厚", "数量"], 20, 20)
        data += row(["G1", "侧板", "2000", "458", "18", "2"], 20, 70)
        data += row(["编号", "名称", "规格", "件数", "单价"], 790, 20)
        data += row(["D1", "底板", "630×420×18", "1", "9999"], 790, 70)
        result = {r["部件编号"]: r for line in readings(data) for r in line.rows}
        self.assertEqual(result["D1"]["长(mm)"], "630")
        self.assertEqual(result["D1"]["数量"], "1")
        self.assertEqual(result["G1"]["数量"], "2")
        self.assertNotIn("单价", result["D1"])

    def test_invalid_repeated_measurement_does_not_create_a_table(self):
        data = row(["编号", "长", "长", "宽", "厚", "数量"], 0, 0)
        data += row(["B1", "500", "700", "400", "18", "1"], 0, 50)
        self.assertFalse(any(item.rows for item in readings(data)))

    def test_single_table_after_parallel_tables(self):
        data = table("A", 20, 20, cm=True) + table("B", 815, 20) + table("C", 420, 540)
        self.check_grid(data, "ABC")
