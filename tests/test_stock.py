# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""直切试排只为核对用量。按件验证留缝、方向与材料，不假定能得到最少张数。"""

from __future__ import annotations

import random
import unittest
from collections import Counter
from dataclasses import replace

from drawing.millwork.fields import example
from drawing.millwork.plan import plan_house
from drawing.millwork.stock import SCALE, StockOptions, simulate


def fixture(parts, stock=(1000, 500), grain="竖纹"):
    plan = plan_house(example())
    seed = next(item for item in plan.pieces if item.owner == "H01")
    plan.project["stock_length"], plan.project["stock_width"] = stock
    plan.pieces = [
        replace(
            seed, grain=grain, measure=replace(seed.measure, code=f"G{i:04d}", length=a, width=b, quantity=n)
        )
        for i, (a, b, n) in enumerate(parts, 1)
    ]
    plan.count = sum(i.measure.quantity for i in plan.pieces)
    return plan


class StockTests(unittest.TestCase):
    def test_gap_and_trim_each_side(self):
        plan = fixture([(493.4, 490, 2)])
        exact = simulate(plan, StockOptions(3.2, 5))
        self.assertEqual(len(exact.sheets), 1)
        self.assertEqual(exact.sheets[0].placements[1].box.x, 501600)
        self.assertEqual(len(simulate(plan, StockOptions(3.201, 5)).sheets), 2)
        none = simulate(plan, StockOptions(3.2, 5.001))
        self.assertFalse(none.sheets)
        self.assertEqual(len(none.held), 2)
        self.assertFalse(none.utilization)
        with self.assertRaisesRegex(ValueError, "占满"):
            simulate(plan, StockOptions(3, 250))

    def test_turn_requires_explicit_permission(self):
        opt = StockOptions(3, 0, True)
        for grain in ("横纹", "竖纹", "未指定", "不限"):
            plan = fixture([(450, 920, 1)], grain=grain)
            self.assertEqual(simulate(plan, opt).placed, int(grain in ("未指定", "不限")))
            item = simulate(plan, StockOptions(3, 0))
            self.assertEqual(item.placed, int(grain == "不限"))
            if item.placed:
                self.assertTrue(item.sheets[0].placements[0].rotated)
            else:
                self.assertIn("纹理", item.held[0].reason)

    def test_offcut_conservation_no_kerf(self):
        for n in (1, 3, 21, 111):
            trial = simulate(fixture([(100, 100, n)]), StockOptions(0, 0))
            self.assertEqual(len(trial.sheets), (n + 49) // 50)
            self.assertEqual(trial.placed, n)
            for page in trial.sheets:
                self.assertEqual(page.used + sum(b.area for b in page.free), trial.area)

    def test_materials_and_sizes_cannot_mix(self):
        plan = fixture([(100, 100, 1)] * 3)
        a, b, c = plan.pieces
        plan.pieces = [
            a,
            replace(b, material="另一种材质"),
            replace(c, measure=replace(c.measure, thickness=22)),
        ]
        trial = simulate(plan, StockOptions(0, 0))
        self.assertEqual(len(trial.sheets), 3)
        wrong = replace(trial.sheets[0], batch=trial.sheets[1].batch)
        with self.assertRaisesRegex(ValueError, "材"):
            replace(trial, sheets=(wrong, *trial.sheets[1:])).verify()

    def test_changed_geometry_and_missing_repeated_board_block_publication(self):
        trial = simulate(fixture([(200, 130, 3)]), StockOptions(3.2, 5))
        sheet = trial.sheets[0]
        rows = list(sheet.placements)
        first = rows[0]

        def verify_edit():
            dirty = replace(sheet, placements=tuple(rows))
            replace(trial, sheets=(dirty, *trial.sheets[1:])).verify()

        rows[0] = replace(first, box=rows[1].box)
        with self.assertRaisesRegex(ValueError, "重叠"):
            verify_edit()
        rows[0] = replace(first, box=replace(first.box, x=0))
        with self.assertRaisesRegex(ValueError, "净板边界"):
            verify_edit()
        rows[0] = replace(first, rotated=True)
        with self.assertRaisesRegex(ValueError, "不能旋转"):
            verify_edit()
        rows.pop(0)
        with self.assertRaisesRegex(ValueError, "漏件"):
            verify_edit()

    def test_options(self):
        for args in (
            (-1, 2),
            (0, -1),
            (51, 0),
            (2, 501),
            (True, 2),
            (0.0001, 2),
            (float("inf"), 0),
            (0, 0, 1),
            (0, 0, True, "no"),
        ):
            with self.assertRaises(ValueError):
                StockOptions(*args)

    def test_realistic_mix_and_locked_default(self):
        p = plan_house(example())
        trial = simulate(p, StockOptions(3.2, 5))
        self.assertEqual(sum(h.blank.item.owner == "T01" for h in trial.held), 9)
        self.assertEqual(trial.placed + len(trial.held), p.count)
        allowed = simulate(p, StockOptions(3.2, 5, True, True))
        self.assertEqual(allowed.placed, 56)
        self.assertEqual([h.blank.item.code for h in allowed.held], ["G0009"])
        self.assertGreater(allowed.utilization, 0.55)
        with self.assertRaises(ValueError):
            simulate(p, StockOptions(3, 5), notes={})

    def test_random_rectangles_are_disjoint_and_repeatable(self):
        rng = random.Random(1375)
        for _ in range(12):
            parts = [(rng.randint(1, 1100), rng.randint(1, 500), rng.randint(1, 3)) for _ in range(35)]
            p = fixture(parts, grain="不限")
            opt = StockOptions(3.2, 5)
            t = simulate(p, opt)
            self.assertEqual(t, simulate(p, opt))
            counts = Counter()
            for sheet in t.sheets:
                for i, a in enumerate(sheet.placements):
                    counts[a.blank.item.code] += 1
                    for b in sheet.placements[i + 1 :]:
                        x, y = a.box, b.box
                        self.assertGreaterEqual(
                            max(y.x - x.x - x.w, x.x - y.x - y.w, y.y - x.y - x.h, x.y - y.y - y.h),
                            3.2 * SCALE,
                        )
            counts.update(h.blank.item.code for h in t.held)
            self.assertEqual(counts, {i.code: i.measure.quantity for i in p.pieces})
