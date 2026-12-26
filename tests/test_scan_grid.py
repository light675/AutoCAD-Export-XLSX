# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""无表头片段的手工分列与复核记录，完全离线，不依赖 OCR 模型。"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from drawing.columns import DIMS
from drawing.scans.drafts import load_session, save_session
from drawing.scans.grid import Area, EmptyArea, Layout, Occupied, accept, infer, preview
from drawing.scans.pipeline import append_page, save_review
from drawing.scans.types import ScanPage, Word
from export_factory_csv import ExportTables

NAMES = ("部件编号", "部件名称", *DIMS, "数量")
RECT = (10, 10, 740, 210)


def row(y, *values):
    return [
        Word(text, 0.99, 40 + i * 120, y - 14, 100 + i * 120, y + 14) for i, text in enumerate(values) if text
    ]


class ScanGrid(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.path = self.folder / "扫描复核" / "review.json"
        self.words = (
            row(46, "G01", "层板", "80", "40", "1.8", "2")
            + row(99, "G02", "侧板", "180", "", "1.8", "3")
            + row(152, "G03", "背板", "180", "80", "0.9", "1")
        )
        self.make_page(self.words + row(270, "G04 底板 830×410×18=1"))

    def make_page(self, words):
        tables = ExportTables()
        append_page(tables, ScanPage(1, 940, 400, words))
        save_review(tables, self.folder, "复核.png")
        (self.path.parent / "page-0001.jpg").write_bytes(b"mock")
        self.session = load_session(self.path)
        self.review = self.session.review
        self.rows = self.session.rows
        self.used = Occupied(self.review, self.rows, 1)
        self.area = Area.select(1, RECT, self.review.words[1])
        self.layout = infer(self.area)

    def test_explicit_order_and_missing_space(self):
        self.assertEqual(len(self.rows), 1)
        self.assertEqual(self.layout.names, ("",) * 6)
        blank, hint = preview(self.area, self.layout, self.used)
        self.assertTrue(hint)
        self.assertFalse(any(i.selection for i in blank))
        data, hint = preview(self.area, replace(self.layout, names=NAMES), self.used, "cm")
        self.assertFalse(hint)
        self.assertEqual(data[1].cells, ["G02", "侧板", "180", "", "1.8", "3"])
        self.assertIn("宽", data[1].reason)
        keys = accept(self.review, self.rows, data)
        self.assertEqual([r["部件编号"] for r in self.rows], ["G01", "G02", "G03", "G04"])
        self.assertEqual([self.rows[1][k] for k in DIMS], ["1800", "", "18"])
        self.assertEqual([r["数量"] for r in self.rows[:3]], ["2", "3", "1"])
        self.assertTrue(all(r["处理"] == "待核" for r in self.rows))
        restored = load_session(save_session(self.session))
        self.assertEqual(len(restored.rows), 4)
        self.assertEqual(restored.review.reader(restored.review.lines[keys[0]]), "框选表格")
        self.assertEqual(restored.review.words[1], self.review.words[1])
        repeated, _ = preview(
            self.area, replace(self.layout, names=NAMES), Occupied(self.review, self.rows, 1)
        )
        self.assertTrue(all(p.reason == "已有记录" for p in repeated))

    def test_replacement_and_stale_record_protection(self):
        self.make_page(
            row(20, "部件编号", "部件名称", "长(cm)", "宽(cm)", "厚(cm)", "件数")
            + row(73, "B02", "封板", "65", "51", "1.8", "2")
        )
        data, hint = preview(self.area, self.layout, self.used)
        self.assertFalse(hint)
        self.assertEqual(data[0].reason, "表头")
        self.assertIs(data[1].replace, self.rows[0])
        self.assertEqual(data[1].selection.records[0]["长(mm)"], "650")
        self.rows[0]["部件名称"] = "手工修改"
        occupied = Occupied(self.review, self.rows, 1)
        self.assertEqual(preview(self.area, self.layout, occupied)[0][1].reason, "已有记录")
        with self.assertRaises(ValueError):
            accept(self.review, self.rows, data[1:])
        self.rows[0]["部件名称"] = "封板"
        self.rows[0]["处理"] = "计入"
        with self.assertRaises(ValueError):
            accept(self.review, self.rows, data[1:])
        self.rows[0]["处理"] = "待核"
        prev = self.rows[0]["图框ID"]
        keys = accept(self.review, self.rows, data[1:])
        self.assertIn(prev, self.review.lines[keys[0]]["核查提示"])
        self.assertEqual(len(self.rows), 1)
        self.assertEqual(self.rows[0]["处理"], "待核")

    def test_conflicts_never_partially_append(self):
        data, _ = preview(self.area, replace(self.layout, names=NAMES), self.used)
        before = dict(self.review.lines)
        with self.assertRaises(ValueError):
            accept(self.review, self.rows, [*data, data[0]])
        self.assertEqual(before, self.review.lines)
        self.assertEqual(len(self.rows), 1)
        bad = replace(self.layout, names=(*NAMES[:4], "部件编号", "数量"))
        self.assertIn("指定一列", preview(self.area, bad, self.used)[1])
        crossed = Layout((70, *self.layout.cuts[1:]), NAMES)
        result, _ = preview(self.area, crossed, self.used)
        self.assertFalse(any(t.selection for t in result))
        self.assertIn("穿字", result[0].reason)

    def test_cannot_infer_anything_from_empty_region_or_stale_cache(self):
        with self.assertRaises(EmptyArea):
            Area.select(1, (3, 3, 9, 10), self.words)
        raw = json.loads(self.path.read_bytes())
        original = raw.pop("words")
        self.path.write_text(json.dumps(raw), encoding="utf-8")
        self.assertEqual(load_session(self.path).review.words, {})
        for wrong in [
            ["wrong", "贴片", 0.9, 40, 31, 100, 59],
            [*original[0][:-1], 499],
            [original[0][0], "x", float("nan"), *original[0][3:]],
        ]:
            raw["words"] = [wrong]
            self.path.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_session(self.path)

    def test_compound_scale_and_ignore_pricing(self):
        words = row(51, "003", "背板", "180x80x0.9", "1", "800.00")
        area = Area.select(1, RECT, words, native=True)
        columns = replace(infer(area), names=("部件编号", "部件名称", "规格", "数量", ""))
        data, msg = preview(area, columns, self.used, "cm")
        self.assertEqual(msg, "")
        record = data[0].selection.records[0]
        self.assertEqual(record["部件编号"], "003")
        self.assertEqual(record["厚(mm)"], "9")
        self.assertNotIn("单价", record)
        self.assertIsNone(data[0].selection.score)
