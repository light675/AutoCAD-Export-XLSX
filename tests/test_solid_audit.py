# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""虚构装配。两份下料统计保持一致时，仍可找到被改动的单个装配实体。"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import ezdxf
from openpyxl import load_workbook

from drawing.millwork.books import Report
from drawing.millwork.cad import create_dxf
from drawing.millwork.evidence import audit_id, piece_evidence
from drawing.millwork.fields import example
from drawing.millwork.inspection import Reading, compare, read_formulas, read_shapes
from drawing.millwork.plan import plan_house
from drawing.millwork.solids import Model, read_solids
from drawing.parts_import import read_parts


class Solids(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.folder = Path(directory.name)
        cls.plan = plan_house(example())
        cls.path = create_dxf(cls.plan, cls.folder / "装配.dxf")
        cls.formulas = read_formulas(cls.path)
        cls.all = cls.formulas.model.solids

    def audit(self, solids):
        right = Reading(list(self.formulas.parts), model=Model(solids))
        result = compare(self.formulas, right)
        result.dxf_id = "1" * 64
        result.dwg_id = "2" * 64
        return result

    def test_cad_agreement_cannot_hide_rounding_or_a_wrong_hinge(self):
        from drawing.millwork.assembly_reference import design_check, require_design

        report = require_design(self.plan, self.formulas)
        self.assertEqual(len(report.formulas.model.solids), 32)
        six = [p for p in self.all if p.role == "door" and p.center[0] > 10000]
        self.assertEqual(len(six), 6)
        self.assertAlmostEqual(six[1].center[0] - six[0].center[0], 449 + 2 / 3, places=5)
        for damage in (
            replace(six[0], center=(round(six[0].center[0], 1), *six[0].center[1:])),
            replace(six[0], hinge="right" if six[0].hinge == "left" else "left"),
        ):
            bad = replace(
                self.formulas,
                model=replace(self.formulas.model, solids=[damage if p == six[0] else p for p in self.all]),
            )
            self.assertTrue(compare(bad, bad).matches)
            check = design_check(self.plan, bad)
            self.assertFalse(check.matches)
            self.assertEqual([r.code for r in check.differences], [six[0].code])
            with self.assertRaisesRegex(ValueError, six[0].code):
                require_design(self.plan, bad)
        with self.assertRaisesRegex(ValueError, "三维装配"):
            require_design(self.plan, replace(self.formulas, model=None))

    def test_drawing_sheet_offset_is_separate_from_assembly(self):
        from drawing.millwork.assembly_reference import design_check

        def moved(dz):
            objects = [
                replace(p, center=(p.center[0] + 86200, p.center[1] - 4600, p.center[2] + dz))
                for p in self.all
            ]
            return replace(self.formulas, model=replace(self.formulas.model, solids=objects))

        self.assertTrue(design_check(self.plan, moved(0)).matches)
        self.assertFalse(design_check(self.plan, moved(0.1)).matches)

    def test_baseline_tolerance_and_membership(self):
        self.assertEqual(len(self.all), 32)
        self.assertEqual(len(self.formulas.model.owners), 16)
        self.assertTrue(self.audit(list(reversed(self.all))).matches)
        first = self.all[0]
        smaller = replace(first, size=(first.size[0] + 0.01, *first.size[1:]))
        self.assertTrue(self.audit([smaller, *self.all[1:]]).matches)
        other = replace(first, cabinet="C70")
        self.assertIn("柜号", self.audit([other, *self.all[1:]]).differences[0].fields)
        larger = replace(first, size=(first.size[0] + 0.011, *first.size[1:]))
        self.assertIn("三维尺寸", self.audit([larger, *self.all[1:]]).differences[0].fields)

    def test_deleting_leading_door_does_not_shift_the_rest(self):
        dropped = next(s for s in self.all if s.role == "door")
        check = self.audit([s for s in self.all if s != dropped])
        self.assertEqual(check.summary()["DXF件数"], check.summary()["DWG件数"])
        self.assertEqual(check.summary()["DWG柜体实体"], 31)
        self.assertFalse(check.matches)
        self.assertEqual([(r.code, r.fields) for r in check.differences], [(dropped.code, ("三维件数",))])

    def test_equal_cuts_different_pose_and_hinge(self):
        shelf = next(s for s in self.all if s.role == "shelf")
        door = next(s for s in self.all if s.role == "door")
        working = list(self.all)
        working[working.index(shelf)] = replace(shelf, center=(*shelf.center[:2], shelf.center[2] + 20))
        working[working.index(door)] = replace(door, hinge="right" if door.hinge == "left" else "left")
        check = self.audit(working)
        self.assertNotEqual(audit_id(check), audit_id(self.audit(self.all)))
        self.assertEqual(
            {r.code: r.fields for r in check.differences},
            {shelf.code: ("三维位置",), door.code: ("铰链方向",)},
        )
        proof = piece_evidence(check, shelf.code, limit=1)
        self.assertNotEqual(proof["dxf_solids"][0]["center"], proof["dwg_solids"][0]["center"])
        self.assertTrue(proof["more"])
        with self.assertRaises(ValueError):
            piece_evidence(check, "unknown")
        with self.assertRaises(ValueError):
            piece_evidence(check, shelf.code, limit=0)

    def test_bad_xdata_and_missing_on_both_sides(self):
        doc = ezdxf.readfile(self.path)
        ent = doc.entitydb[self.all[0].handle]
        ent.discard_xdata("AX_WOOD_1")
        model = read_solids(doc)
        self.assertEqual(len(model.solids), 31)
        self.assertIn(ent.dxf.handle, str(model.errors))
        left = Reading(self.formulas.parts, model=Model([], owners=self.formulas.model.owners))
        right = Reading(self.formulas.parts, model=Model())
        check = compare(left, right)
        self.assertEqual(len(check.differences), len(self.formulas.model.owners))

    def test_measured_corners_and_reimport(self):
        records = "U|4\nB|AX-CUT|A1|1|18\nP|20|40\nP|120|40\nP|120|70\nP|20|70\nT|AX-ID|A2|60|45|G0001 封板\nEND|2\n"
        measure = read_shapes(records)
        check = compare(Reading(measure.parts), measure)
        check.dxf_id, check.dwg_id = "11", "22"
        detail = piece_evidence(check, "G0001")
        self.assertEqual(detail["dwg_contours"][0]["text_handle"], "A2")
        self.assertEqual(detail["dwg_contours"][0]["corners"][2], (120, 70))
        full = self.audit(self.all)
        books = Report(full, self.plan).save(self.folder)
        for path in books[:2]:
            self.assertEqual(len(read_parts(path).rows), 31)
        workbook = load_workbook(books[-1], read_only=True)
        try:
            self.assertEqual(workbook["DWG 三维"].max_row, 36)
            self.assertEqual(workbook["DXF 三维"].max_row, 36)
        finally:
            workbook.close()
