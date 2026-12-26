# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""打印报价、跨行编号和复合单位的回归测试。"""

from __future__ import annotations

import unittest
from collections import Counter

from drawing.columns import DIMS
from drawing.part_table import locate, row_data
from drawing.scans.group_codes import link_group_codes
from drawing.scans.rows import read_single_row, readings
from drawing.scans.types import Word
from drawing.tabular import Sheet
from quote_data import number


def band(y, values, *, offset=0):
    return [
        Word(value, 0.99, 70 + 120 * (i + offset), y - 12, 130 + 120 * (i + offset), y + 12)
        for i, value in enumerate(values)
        if value
    ]


def values(record):
    return tuple(record.get(k) for k in ("部件编号", "部件名称", *DIMS, "数量"))


class HeaderTests(unittest.TestCase):
    def test_quote_neighbor_context_and_left_alignment(self):
        labels = band(
            60, ["序号", "编二", "产品 / 项目", "现格（mm）", "件数", "计费量", "单位", "单价", "金额"]
        )
        cells = band(109, ["1", "G01", "", "903×621×18", "2", "1.122", "平方", "65.00", "72.93"])
        cells.append(Word("侧板", 0.98, 244, 99, 297, 119))
        head, entry = readings(labels + cells)
        self.assertIn("编二", head.warning)
        self.assertIn("现格", head.raw)
        self.assertEqual(values(entry.rows[0]), ("G01", "侧板", "903", "621", "18", "2"))
        self.assertNotIn("单价", entry.rows[0])
        self.assertNotIn("金额", entry.rows[0])
        self.assertEqual(read_single_row(cells, labels).rows, entry.rows)
        unknown = band(60, ["编二", "名称", "现格（mm）", "件数"])
        self.assertFalse(any(t.kind == "表头" for t in readings(unknown)))

    def test_faint_headers_remain_visible_and_unrelated_columns_not_assumed(self):
        labels = ["序号", "编二", "产品/项", "格mm", "牛数", "计费量", "单位单价(元)", "金额(元)"]
        cells = band(105, ["2", "G01", "底板", "600×300×18", "5", "1.8", "平方", "54"])
        head, entry = readings(band(62, labels) + cells)
        self.assertIn("牛数", head.warning)
        self.assertEqual(entry.rows[0]["数量"], "5")
        for wrong in ("总价", "件重", "倍数"):
            labels[4] = wrong
            result = readings(band(62, labels) + cells)
            self.assertFalse(any(line.kind == "表头" for line in result))

    def test_two_story_header_and_price_columns(self):
        labels = band(50, ["规格尺寸（cm）"], offset=3)
        labels += band(69, ["部件编号", "部件名称", "", "", "", "件数", "数量", "单位"])
        labels += band(88, ["长", "宽", "厚(mm)"], offset=2)
        cells = band(138, ["C27", "层板", "1,002", "36.5", "18", "2", "6.12", "平方"])
        result = readings(labels + cells)
        self.assertEqual(Counter(w for r in result for w in r.words), Counter(labels + cells))
        head, entry = result
        self.assertEqual(head.kind, "表头")
        self.assertEqual(values(entry.rows[0]), ("C27", "层板", "10020", "365", "18", "2"))
        self.assertEqual(read_single_row(cells, head.words).rows, entry.rows)

    def test_units_across_input_formats(self):
        for text, expected in [
            ("60 × 50 × 1.8", ("600", "500", "18")),
            ("60 × 50 × 18mm", ("60", "50", "18")),
            ("0.6m×50×18mm", ("600", "500", "18")),
            ("60×50 厚1.8", ("600", "500", "18")),
        ]:
            rows = [["产品/项目", "规格 (cm)", "件数"], ["底板", text, "2"]]
            sheet = Sheet("明细", rows)
            _, fields = locate(sheet)
            with self.subTest(text=text):
                expected = (None, "底板", *expected, "2")
                self.assertEqual(values(row_data(sheet, 1, fields)), expected)
                item = readings(band(60, rows[0]) + band(100, rows[1]))[-1]
                self.assertEqual(values(item.rows[0]), expected)
        pair = readings(band(60, rows[0]) + band(100, ["门", "60×50", "2"]))[-1].pair
        self.assertEqual(pair["尺寸二(mm)"], 500)

    def test_group_unit_limited_to_children(self):
        sheet = Sheet(
            "板件",
            [
                ["名称", "规格尺寸(cm)", "", "", "件数"],
                ["", "长", "宽", "厚(mm)", ""],
                ["底板", "65", "32", "18", "2"],
            ],
        )
        header, fields = locate(sheet)
        self.assertEqual(header.data, 3)
        record = row_data(sheet, 2, fields)
        self.assertEqual([number(record[k], dim=True) for k in DIMS], [650, 320, 18])
        self.assertEqual(record["数量"], "2")

    def test_horizontal_gaps_and_data_prevent_header_merge(self):
        old = band(10, ["部件编号", "名称", "", "", "", "数量"])
        axes = band(110, ["长", "宽", "厚"], offset=2)
        record = band(155, ["X01", "层板", "603", "321", "18", "4"])
        data = readings(old + axes + record)
        self.assertNotIn("部件编号", data[-1].rows[0])
        self.assertEqual(data[-1].rows[0].get("数量"), "")


def grouped(codes, totals, serials=("1", "2", "3")):
    words = band(60, ["序号", "部件编号", "部件名称", "长", "宽", "厚", "件数", "计费量", "单位", "编号小计"])
    for i, s in enumerate(serials):
        words += band(
            110 + 50 * i, [s, codes[i], "层板", "800", "381", "18", str(i + 1), "0.8", "平方", totals[i]]
        )
    return readings(words)


class MergedIds(unittest.TestCase):
    def test_recover_only_from_centered_subtotal_and_code(self):
        entries = grouped(["", "G02", ""], ["", "1,024.00", ""])
        originals = [e.raw for e in entries]
        link_group_codes(entries, [(30, 235, 1300)])
        self.assertEqual([r["部件编号"] for e in entries for r in e.rows], ["G02"] * 3)
        self.assertEqual([r["数量"] for e in entries for r in e.rows], ["1", "2", "3"])
        self.assertEqual([e.context for e in entries], [(), (3,), (), (3,)])
        self.assertEqual([e.raw for e in entries], originals)

    def test_code_centered_between_two_rows(self):
        entries = grouped(["", ""], ["", ""], ("7", "8"))
        code = readings(band(135, ["G01"], offset=1) + band(135, ["25.00"], offset=9))
        entries.extend(code)
        link_group_codes(entries, [(30, 185, 1300)])
        self.assertEqual([r["部件编号"] for e in entries for r in e.rows], ["G01", "G01"])

    def test_no_copy_without_evidence(self):
        for codes, totals, seq, lines in [
            (["", "G02", ""], ["", "25", ""], "123", []),
            (["", "G02", ""], ["", "25", ""], "123", [(280, 235, 1300)]),
            (["", "G02", ""], ["", "", ""], "123", [(30, 235, 1300)]),
            (["", "G02", ""], ["", "50", ""], "134", [(30, 235, 1300)]),
            (["", "G02", "X03"], ["", "50", ""], "123", [(30, 235, 1300)]),
            (["G02", "", ""], ["50", "", ""], "123", [(30, 235, 1300)]),
            (["", "G02", ""], ["", "25", ""], "123", [(30, 135, 1300), (30, 235, 1300)]),
        ]:
            with self.subTest(codes=codes, totals=totals, seq=seq, lines=lines):
                entries = grouped(codes, totals, seq)
                link_group_codes(entries, lines)
                self.assertEqual([r.get("部件编号", "") for e in entries for r in e.rows], codes)
                self.assertFalse(any(e.context for e in entries))
