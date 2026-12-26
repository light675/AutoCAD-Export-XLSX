# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""同一报价中成套比较的隔离、重复行、变更和草稿重算。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from csv_to_quote_xlsx import DATA_START, QUOTE, SUMMARY, create_workbook
from desktop_models import Project
from drawing.offers.pricing import Pricing
from drawing.revisions.frame_sheet import TITLE
from drawing.revisions.frames import comparisons, from_lines, from_pricing
from quote_data import prepare_lines
from review_groups import collect_groups


def entry(frame, length=780, count=2, *, name="层板", code="B03", client="样板", day="20260618", process=""):
    return {
        "图框ID": frame,
        "客户姓名": client,
        "部件编号": code,
        "部件名称": name,
        "长(mm)": length,
        "宽(mm)": 350,
        "厚(mm)": 18,
        "数量": count,
        "备注/工艺": process,
        "数量来源": "图中标注",
        "下单日期": day,
        "版本状态": "同日多框冲突(待核)" if code else "无编号保留(按日期人工核)",
    }


def compare(rows):
    return list(comparisons(from_lines(prepare_lines(rows), DATA_START)))


class FrameTests(unittest.TestCase):
    def test_no_joins_across_client_date_or_code(self):
        rows = [entry("A"), entry("B", client="另一客户"), entry("C", day="20260619"), entry("D", code="B04")]
        self.assertEqual(compare(rows), [])
        self.assertEqual(collect_groups(prepare_lines([rows[0], rows[2]]), DATA_START), [])
        pairs = compare(rows + [entry("E"), entry("F", day="20260619")])
        self.assertEqual([(p.a[0].frame, p.b[0].frame) for p in pairs], [("A", "E"), ("C", "F")])

    def test_unnamed_is_whole_set_with_multiplicities(self):
        def new(frame, **kw):
            return entry(frame, code="", **kw)

        rows = [new("A"), new("A"), new("B"), new("C"), new("C", process="倒角"), new("D"), new("D")]
        (pair,) = compare(rows)
        self.assertEqual((pair.a[0].frame, pair.b[0].frame), ("A", "D"))
        self.assertEqual([d.label for d in pair.compare()], ["相同", "相同"])
        self.assertFalse(compare([new("A"), new("B") | {"数量来源": "推断"}]))
        self.assertFalse(compare([new("A"), new("B") | {"产品名称/总要求": "右开"}]))
        self.assertFalse(compare([new("A"), new("B") | {"单位": "件"}]))

    def test_multisets_do_not_guess_repeated_names(self):
        rows = [entry("A", i) for i in (720, 780, 780, 790)]
        rows += [entry("B", i) for i in (780, 800, 780, 810)]
        (pair,) = compare(rows)
        diffs = pair.compare()
        self.assertCountEqual([d.label for d in diffs], ["相同"] * 2 + ["仅左侧"] * 2 + ["仅右侧"] * 2)
        consumed = [p.quote for d in diffs for p in (d.left, d.right) if p]
        self.assertCountEqual(consumed, range(DATA_START, DATA_START + len(rows)))

    def test_only_shortest_frame_is_repeated(self):
        rows = [entry("X", 700 + i) for i in range(40)] + [entry(f"F{i}") for i in range(20)]
        pairs = compare(rows)
        self.assertEqual(len(pairs), 20)
        self.assertTrue(all(len(p.a) == 1 for p in pairs))
        self.assertLess(sum(len(p.a) + len(p.b) for p in pairs), len(rows) * 2)

    def test_export_uses_live_links_and_does_not_select_version(self):
        rows = [entry("F2", 780, 3, process="左开"), entry("F10", 800, 2, process="右开")]
        # 图框排序采用自然序，差值一律按右列减左列。
        (pair,) = compare(rows)
        (delta,) = pair.compare()
        self.assertEqual(delta.fields, ("尺寸", "件数", "工艺"))
        self.assertIn("长 +20 mm", delta.detail)
        self.assertIn("件数 -1", delta.detail)
        self.assertIn("左开 → 右开", delta.detail)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "样例.xlsx"
            create_workbook(path.with_suffix(".csv"), rows, path, project=Project())
            wb = load_workbook(path)
            try:
                sheet = wb[TITLE]
                self.assertEqual(sheet["H5"].value, delta.detail)
                self.assertEqual(sheet["I5"].hyperlink.location, f"'{QUOTE}'!M{DATA_START}")
                self.assertEqual(sheet["J5"].hyperlink.location, f"'{QUOTE}'!M{DATA_START + 1}")
                self.assertEqual(wb[SUMMARY]["E3"].hyperlink.location, f"'{TITLE}'!A1")
                self.assertEqual(sheet.auto_filter.ref, "A4:J5")
            finally:
                wb.close()
            editor = Pricing.open(path)
            self.assertEqual(editor.calc.counts["待核"], 2)
            (pair,) = comparisons(from_pricing(editor))
            self.assertEqual(pair.compare()[0].detail, delta.detail)
            self.assertFalse(editor.edits)
            editor.change(QUOTE, DATA_START, 3, "780")
            (pair,) = comparisons(from_pricing(editor))
            self.assertEqual(pair.compare()[0].fields, ("件数", "工艺"))
            self.assertEqual(editor.calc.counts["待核"], 2)
