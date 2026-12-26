# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""连续门扇运动和复核证据。"""

import math
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from openpyxl import load_workbook

from drawing.cabinet.checks import Options, check_assembly
from drawing.cabinet.geometry import first_swing_clash, opened, separation
from drawing.cabinet.model import Assembly, Panel
from drawing.cabinet.report import export_workbook
from drawing.cabinet.swing import sweep


class SwingTests(TestCase):
    def setUp(self):
        self.door = Panel.from_min("D", "左门板", (0, 0, 0), (920, 18, 2000), hinge="left")
        a = math.radians(2.5)
        point = (900 * math.cos(a) + 9 * math.sin(a), -900 * math.sin(a) + 9 * math.cos(a), 900)
        self.pin = Panel("P", "突出件", point, (2, 2, 60))

    def test_narrow_collision_between_whole_steps(self):
        self.assertTrue(all(separation(opened(self.door, a), self.pin).distance > 0 for a in range(0, 91, 5)))
        hit = sweep(self.door, [self.pin], 0.2).hit
        self.assertAlmostEqual(hit.start, 1.874086, 5)
        self.assertAlmostEqual(hit.end, 3.127313, 5)
        self.assertLess(hit.start, hit.witness)
        self.assertGreater(hit.end, hit.witness)
        self.assertAlmostEqual(separation(opened(self.door, hit.witness), self.pin).distance, -hit.depth)
        for angle in (hit.start, hit.end):
            self.assertAlmostEqual(separation(opened(self.door, angle), self.pin).distance, -0.2, 5)
        self.assertAlmostEqual(first_swing_clash(self.door, [self.pin], 0.2)[0], hit.witness)

    def test_mirror_and_joint_rotation(self):
        mirrored = replace(self.door, hinge="right")
        x, y, z = self.pin.center
        target = replace(self.pin, center=(920 - x, y, z))
        left = sweep(self.door, [self.pin], 0.2).hit
        right = sweep(mirrored, [target], 0.2).hit
        self.assertAlmostEqual(left.start, right.start)
        self.assertAlmostEqual(left.end, right.end)
        for degrees in (28, 90, 132, 276):
            angle = math.radians(degrees)

            def rotate(p, angle=angle, degrees=degrees):
                x, y, z = p.center
                return replace(
                    p,
                    center=(
                        4000 + x * math.cos(angle) - y * math.sin(angle),
                        5032 + x * math.sin(angle) + y * math.cos(angle),
                        z,
                    ),
                    rotation=(0, 0, degrees),
                )

            answer = sweep(rotate(self.door), [rotate(self.pin)], 0.2).hit
            self.assertAlmostEqual(answer.start, left.start)
            self.assertAlmostEqual(answer.end, left.end)

    def test_beyond_90_and_end_truncation(self):
        rear = Panel("t", "限制板", (-350, -200, 100), (18, 70, 100))
        self.assertIsNone(sweep(self.door, [rear], 0.2).hit)
        self.assertIsNone(sweep(self.door, [rear], 0.2, 135).hit)
        h = sweep(self.door, [rear], 0.2, 149.5).hit
        self.assertGreater(h.start, 145)
        self.assertEqual(h.end, 149.5)
        earliest = sweep(self.door, [rear, self.pin], 0.2, 180).hit
        self.assertEqual(earliest.other, self.pin)
        for bad in [0, 181, True, float("nan"), "90"]:
            with self.assertRaises(ValueError):
                Options(max_opening=bad)

    def test_above_below_and_grazing_are_clear(self):
        limits = [
            replace(self.pin, center=(800, -12, 2030)),
            replace(self.pin, center=(800, -12, -30)),
            Panel("T", "接触", (460, 28, 500), (920, 20, 1000)),
        ]
        for t in (0, 0.2, 2):
            r = sweep(self.door, limits, t, 180)
            self.assertIsNone(r.hit)
            self.assertEqual(r.uncertain, 0)

    def test_tilted_targets_verify_real_intersection_and_report_limits(self):
        oblique = replace(self.pin, rotation=(24, 42, 36))
        h = sweep(self.door, [oblique], 0.2).hit
        self.assertIsNone(h.end)
        self.assertLess(separation(opened(self.door, h.witness), oblique).distance, -0.2)
        with patch("drawing.cabinet.swing.MAX_REFINEMENTS", 0):
            report = check_assembly(Assembly([self.door, oblique]))
        self.assertIn("开门路径待核", [x.rule for x in report.findings])
        self.assertEqual(report.travel[0].uncertain, 1)
        self.assertEqual(report.travel[0].status, "待人工核对")

    def test_missing_hinges_and_disabled_doors_are_distinct(self):
        def state(d, options=None):
            return check_assembly(Assembly([d]), options).travel[0].status

        self.assertEqual(state(replace(self.door, hinge="")), "未指定铰链")
        self.assertEqual(state(replace(self.door, rotation=(6, 0, 0))), "铰轴未确定")
        self.assertEqual(state(self.door, Options(swing=False)), "未启用")
        self.assertEqual(state(self.door), "未发现干涉")

    def test_local_gap_after_turning_cabinet(self):
        a = replace(self.door, rotation=(0, 0, 90))
        b = replace(a, code="D2", center=(460, 929.7, 1000))
        findings = check_assembly(Assembly([a, b])).findings
        self.assertIn("门缝偏小", [f.rule for f in findings])

    def test_travel_evidence_in_workbook(self):
        report = check_assembly(Assembly([self.door, self.pin]), Options(max_opening=112))
        self.assertEqual(len(report.travel), 1)
        with TemporaryDirectory() as tmp:
            path = export_workbook(report, Path(tmp) / "cabinet.xlsx")
            book = load_workbook(path)
            ws = book["开门轨迹"]
            self.assertEqual(ws["D5"].value, 112)
            self.assertEqual(ws["F5"].value, "P")
            self.assertAlmostEqual(ws["G5"].value, 1.87409, 4)
            self.assertAlmostEqual(ws["I5"].value, report.travel[0].witness, 5)
            self.assertGreater(ws["J5"].value, 9.0)
            book.close()
