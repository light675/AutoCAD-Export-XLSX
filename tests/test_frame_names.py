# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""图框号匹配、参考文件约束、复核清单与手动选择。"""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from openpyxl import load_workbook

from drawing.naming.provider import safe_rows
from drawing.naming.report import write_review
from drawing.naming.review import compare
from drawing.naming.save import write_names
from drawing.naming.suggest import plan_names, suggest
from drawing.naming.types import Item, Suggestion


class FrameMatching(unittest.TestCase):
    def setUp(self):
        self.blank = Item(
            "S1R2", "CSV", 2, 5, sizes=(810, 320, 18), frame_handle="00B3f", layout="Model", title="A05"
        )
        self.known = replace(
            self.blank,
            key="S1R4",
            row=4,
            name="顶板",
            sizes=(320, 810, 18),
            frame_handle="b3F",
            layout="model",
        )

    def test_sorted_dimensions_and_tolerance(self):
        for delta, method in ((0, "同框同尺寸"), (0.1, "同框近似"), (-0.2, "同框近似")):
            known = replace(self.known, sizes=(320, 810 + delta, 18))
            proposal = suggest([self.blank], [known])[0][self.blank.key]
            self.assertEqual(proposal.method, method)
            self.assertFalse(proposal.reliable)
            self.assertIn(f"{abs(delta):g} mm", proposal.reason)
            self.assertIn("第 4 行", proposal.reason)
        for sizes in ((320, 810.201, 18), (321, 810, 18), (320, 810, 15)):
            self.assertFalse(suggest([self.blank], [replace(self.known, sizes=sizes)])[0])

    def test_ambiguous_sizes_and_context(self):
        record = replace(self.known, name="底板", sizes=(320, 810.1, 18))
        proposals, alternatives = suggest([self.blank], [self.known, record])
        self.assertFalse(proposals)
        self.assertCountEqual(alternatives[self.blank.key], ["顶板", "底板"])
        for ctx in (
            dict(layout="图纸空间"),
            dict(title="B07"),
            dict(frame_handle="0"),
            dict(frame_handle="2AF"),
            dict(frame_handle="无"),
        ):
            row = suggest([self.blank], [replace(self.known, **ctx)])[0][self.blank.key]
            self.assertFalse(row.reliable)
            self.assertNotIn("同框", row.method)

    def test_same_code_reused_elsewhere(self):
        blank = replace(self.blank, code="ABC")
        known = replace(self.known, code="abc")
        self.assertTrue(suggest([blank], [known])[0][blank.key].reliable)
        other = replace(known, frame_handle="5D")
        self.assertFalse(suggest([blank], [other])[0][blank.key].reliable)
        conflict = replace(known, code="", name="底板")
        self.assertFalse(suggest([blank], [other, conflict])[0])
        self.assertFalse(suggest([replace(blank, notes="顶板与底板")], [known])[0])

    def test_notes_and_privacy(self):
        row = replace(self.blank, notes="顶板")
        self.assertTrue(suggest([row], [self.known])[0][row.key].reliable)
        self.assertEqual(
            safe_rows([row]), [{"id": "S1R2", "mm": [810, 320, 18], "qty": None, "hints": ["顶板"]}]
        )
        self.assertFalse(suggest([replace(self.blank, notes="背板")], [self.known])[0])


class ReviewWorkbook(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.target = self.root / "待补.csv"
        self.ref = self.root / "参考.csv"
        self.output = self.root / "复核.xlsx"
        self.target.write_text(
            "长边,短边,数量,所属图框Handle,备注,布局名称\n600,320,1,EF,=1+1,Model\n430,300,2,5E,左侧板,Model\n370,130,3,6D,,Model",
            encoding="utf8",
        )
        self.ref.write_text("长,宽,厚,部件名称,图框句柄,布局\n320,600,18,顶板,00ef,Model", encoding="utf8")
        self.plan = plan_names(self.target, self.ref)
        self.ai = {
            "S1R2": Suggestion("S1R2", "底板", 0.97, "AI 建议", "仅作提示"),
            "S1R3": Suggestion("S1R3", "左侧板", 0.82, "AI 建议", "同备注"),
        }

    def test_stale_reference(self):
        self.assertIn("参考 CSV 第 2 行", self.plan.suggestions["S1R2"].reason)
        self.ref.write_text("换了一份资料", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "参考资料"):
            write_names(self.plan.source, {"S1R2": "顶板"})
        with self.assertRaisesRegex(ValueError, "参考资料"):
            write_review(self.plan, self.output)
        self.assertFalse(self.output.exists())

    def test_conflicting_names_and_agreement(self):
        rev = compare(self.plan, "S1R2", self.ai["S1R2"])
        self.assertTrue(rev.conflict)
        self.assertIsNone(rev.choice)
        self.assertCountEqual(rev.options, ["顶板", "底板"])
        rev = compare(self.plan, "S1R2", self.ai["S1R2"], "层板")
        self.assertEqual(rev.choice.name, "层板")
        self.assertTrue(rev.conflict)
        rev = compare(self.plan, "S1R3", self.ai["S1R3"])
        self.assertTrue(rev.agreed)
        self.assertTrue(rev.choice.reliable)

    def test_report_preserves_literal_text_and_no_overwrite(self):
        path = write_review(self.plan, self.output, {"S1R3": "左侧板"}, self.ai)
        book = load_workbook(path)
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ["补名复核", "依据明细"])
        summary = book.active
        self.assertEqual(summary["E5"].value, "有分歧")
        self.assertIsNone(summary["F5"].value)
        self.assertEqual(summary["G5"].value, "顶板")
        self.assertEqual(summary["H5"].value, "底板")
        self.assertEqual(summary["F6"].value, "左侧板")
        self.assertEqual(summary["E7"].value, "缺依据")
        self.assertEqual(summary.max_row, 7)
        self.assertEqual(book.worksheets[1]["E5"].value, "=1+1")
        self.assertFalse(any(c.data_type == "f" or c.hyperlink for sheet in book for r in sheet for c in r))
        self.assertNotEqual(write_review(self.plan, path), path)
        with self.assertRaises(ValueError):
            write_review(self.plan, path, {"S1R99": "底板"})
