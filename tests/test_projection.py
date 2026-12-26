# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""板件一致，图面也可能被改动。把这两种检查分别保留。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import ezdxf
from openpyxl import load_workbook

from drawing.millwork.books import Report
from drawing.millwork.cad import create_dxf
from drawing.millwork.fields import example
from drawing.millwork.inspection import TOLERANCE, compare
from drawing.millwork.plan import plan_house
from drawing.millwork.projection import compare_views, read_views


class Views(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.plan = plan_house(example())
        cls.path = create_dxf(cls.plan, cls.root / "参考.dxf")
        cls.original = read_views(ezdxf.readfile(cls.path))

    def setUp(self):
        self.doc = ezdxf.readfile(self.path)

    def on_layer(self, name):
        return [ent for ent in self.doc.modelspace() if ent.dxf.layer == "AX-" + name]

    def result(self):
        return compare_views(self.original, read_views(self.doc), TOLERANCE)

    def test_same_geometry_and_minor_rounding(self):
        self.on_layer("BODY")[0].translate(0.01, 0, 0)
        first = self.result()
        self.assertGreater(first.dim_count, 60)
        self.assertFalse(first.changes)
        self.assertTrue(first.page(0, 10, False)["more"])
        self.assertFalse(first.page()["rows"])
        self.assertEqual(first.page(0, 1, False)["total"], first.dim_count)
        for offset, limit in ((0, False), (-1, 5), (5, 81)):
            with self.assertRaises(ValueError):
                first.page(offset, limit)
        self.on_layer("BODY")[0].translate(0.001, 0, 0)
        self.assertEqual(len(self.result().changes), 1)

    def test_geometry_display_deletion_and_hidden_text(self):
        elements = [self.on_layer(n)[0] for n in ("DOOR", "VOID", "DIM", "TEXT", "HINGE")]
        handles = {e.dxf.handle for e in elements}
        for e in elements[:2]:
            e.translate(8, 0, 0)
        elements[2].dxf.text = "6000"
        elements[3].dxf.invisible = 1
        self.doc.modelspace().delete_entity(elements[-1])
        changed = self.result()
        self.assertEqual({r.handle for r in changed.changes}, handles)
        self.assertIn("被隐藏", str(changed.page()))
        self.assertIn("被覆盖", str(changed.page()))
        self.assertNotIn(self.plan.project["title"], str(changed.page(0, 80, False)))
        audit = compare(self.plan.expected(), self.plan.expected())
        self.assertTrue(audit.matches)
        audit.views = changed
        self.assertFalse(audit.matches)
        self.assertEqual(audit.summary()["差异"], 0)
        self.assertEqual(audit.summary()["图面差异"], 5)
        workbook = Report(audit, self.plan).save(self.root)[-1]
        book = load_workbook(workbook)
        self.addCleanup(book.close)
        self.assertEqual(book["核验概览"]["A11"].hyperlink.location, "'图面核对'!A1")
        self.assertIn("图面差异 5 处", book["核验概览"]["B8"].value)
        marks = book["图面核对"]
        self.assertEqual([marks.cell(i, 1).value for i in range(5, 11)], ["差异"] * 5 + ["一致"])
        self.assertEqual({marks.cell(i, 2).value for i in range(5, 10)}, handles)

    def test_content_change_and_dimension_value(self):
        text = self.on_layer("TITLE")[0]
        text.dxf.text = "新的项目名称"
        dim = self.on_layer("DIM")[0]
        dim.dxf.defpoint3 += (30, 0, 0)
        by_handle = {p.handle: p for p in self.result().changes}
        self.assertEqual(len(by_handle), 2)
        self.assertEqual(by_handle[text.dxf.handle].reason, "图面文字变化")
        delta = by_handle[dim.dxf.handle]
        self.assertIn("长度变化", delta.reason)
        self.assertAlmostEqual(delta.right - delta.left, 30)
        self.assertEqual(len(compare_views({}, {}, TOLERANCE).changes), 2)

    def test_matching_override_cannot_prove_real_measurement(self):
        dim = self.on_layer("DIM")[0]
        dim.dxf.text = "12"
        same = read_views(self.doc)
        result = compare_views(same, same, TOLERANCE)
        self.assertEqual(len(result.changes), 1)
        self.assertIn("标注文字被覆盖", result.changes[0].reason)
