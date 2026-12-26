# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""内部工作簿到独立客户报价。任何用户公式都不执行，也不用可能过期的缓存。"""

from __future__ import annotations

import html
import math
import os
import random
import tempfile
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

from csv_to_quote_xlsx import create_workbook
from desktop_models import Project
from drawing.offers.reader import read_offer, verify_snapshot
from drawing.offers.workbook import export_excel
from drawing.pipeline import export_to_stage
from drawing.print_layout import partition
from drawing.quote_template import PRINT
from review_groups import REVIEW


def product(i):
    return dict(
        zip(
            ("部件编号", "部件名称", "长(mm)", "宽(mm)", "厚(mm)", "数量", "单价", "单位", "备注/工艺"),
            (f"G{i // 2:03}", "右侧板", "1500", "460", "18", "3", "8.25", "平方", "禁止对外的核查文字"),
        )
    )


class CustomerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.path = self.tmp / "内部报价.xlsx"
        self.project = Project(
            company="厂名示例",
            customer="客户甲",
            customer_phone="EXAMPLE-CUSTOMER-PHONE",
            address="TEST-PRIVATE-ADDRESS",
            prices={"平方": 100, "米": 20, "件": 12},
        )

    def prepare(self, rows):
        create_workbook(self.tmp / "private-example.dxf", rows, self.path, project=self.project)

    def modify(self, values):
        wb = load_workbook(self.path)
        for pos, value in values.items():
            if isinstance(pos, tuple):
                wb[pos[0]][pos[1]] = value
            else:
                wb[PRINT][pos] = value
        wb.save(self.path)
        wb.close()

    def test_customer_copy_is_new_and_self_contained(self):
        self.prepare(
            [
                product(0),
                product(1),
                dict(product(2), 处理="排除", 部件名称="绝不外发"),
                dict(product(3), 版本状态="无日期", 部件名称="另行核定"),
            ]
        )
        source = self.path.read_bytes()
        snap = read_offer(self.path)
        self.assertEqual((snap.excluded, snap.pending), (1, 1))
        self.assertEqual(snap.offer.products, 2)
        self.assertEqual(snap.offer.total, Decimal("34.16"))
        self.assertEqual([p.code for p in snap.offer.items], ["G000", "G000"])
        saved = export_excel(snap.offer, self.path)
        self.assertNotEqual(saved, self.path)
        self.assertEqual(self.path.read_bytes(), source)
        with ZipFile(saved) as z:
            data = html.unescape(
                " ".join(z.read(k).decode("utf-8") for k in z.namelist() if k.endswith((".xml", ".rels")))
            )
        for part in (
            "private-example",
            "TEST-PRIVATE",
            "EXAMPLE-CUSTOMER",
            "绝不外发",
            "另行核定",
            "禁止对外",
            "待核",
            'TargetMode="External"',
            "<f>",
            "<f ",
            'state="hidden"',
        ):
            self.assertNotIn(part, data)
        wb = load_workbook(saved)
        self.assertEqual(wb.sheetnames, ["客户报价"])
        self.assertEqual(wb.active["H8"].value, 34.16)
        wb.close()

    def test_catalog_direct_and_fee_calculation(self):
        self.prepare(
            [dict(product(0), 单价=""), dict(product(1), 单位="米"), dict(product(2), 单位="件", 单价="0")]
        )
        self.modify({"J14": 12, "H15": 2, "J15": 45, "A16": "开孔", "H16": 3, "J16": 6.25})
        offer = read_offer(self.path).offer
        self.assertEqual(
            [i.amount for i in offer.items], list(map(Decimal, ("207", "37.13", "0", "24.84", "90", "18.75")))
        )
        self.assertEqual(offer.fees, 3)
        self.assertEqual(offer.total, Decimal("377.72"))

    def test_change_after_preview_must_be_read_again(self):
        self.prepare([product(0)])
        seen = read_offer(self.path)
        verify_snapshot(seen)
        self.modify({"J10": 20})
        with self.assertRaisesRegex(ValueError, "重新读取"):
            verify_snapshot(seen)
        self.assertEqual(read_offer(self.path).offer.total, Decimal("41.40"))

    def test_free_text_formulas_and_invalid_values_never_count(self):
        for change in (
            {"J10": None},
            {"J10": "12"},
            {"J10": "=99+2"},
            {"J10": -1},
            {"J10": "=SUM('[prices.xlsx]Rates'!A1)"},
            {"G10": 1.5},
            {"H10": "=4"},
            {"K10": "=888"},
            {"D10": 0},
            {"G10": True},
            {"M10": "计入 "},
            {"I2": "=0"},
            {"K17": "=1"},
        ):
            with self.subTest(change=change):
                self.prepare([product(0)])
                self.modify(change)
                with self.assertRaises(ValueError):
                    read_offer(self.path)

    def test_pending_row_changed_amount_and_no_valid_products(self):
        self.prepare([product(0), dict(product(1), 版本状态="无日期")])
        self.modify({"K11": 1000})
        with self.assertRaisesRegex(ValueError, "K11"):
            read_offer(self.path)
        self.prepare([dict(product(0), 处理="排除")])
        with self.assertRaisesRegex(ValueError, "没有已计入"):
            read_offer(self.path)

    def test_comparison_and_repeated_selections(self):
        result = export_to_stage(None, self.tmp, self.project)
        self.path = self.tmp / result.workbook
        initial = read_offer(self.path)
        self.assertEqual(initial.offer.products, 3)
        self.modify({(REVIEW, "J5"): "计入"})
        self.assertEqual(read_offer(self.path).offer.products, 4)
        self.modify({(REVIEW, "J6"): "计入"})
        self.assertEqual(read_offer(self.path).offer.total, initial.offer.total)
        self.modify({(REVIEW, "K6"): '="计入"'})
        with self.assertRaisesRegex(ValueError, "K6"):
            read_offer(self.path)

    def test_customer_name_is_literal(self):
        self.prepare([dict(product(0), 部件名称="=1+1")])
        offer = read_offer(self.path).offer
        identity = replace(offer.identity, note='=HYPERLINK("#A1")', customer="+编号示例")
        saved = export_excel(replace(offer, identity=identity), self.tmp / "客户.xlsx")
        book = load_workbook(saved)
        self.assertEqual(book.active["C6"].value, "=1+1")
        self.assertEqual(book.active["C6"].data_type, "s")
        self.assertFalse(any(c.data_type == "f" for row in book.active for c in row))
        book.close()

    def test_long_workbook_has_print_breaks_and_repeated_header(self):
        self.prepare([product(i) for i in range(95)])
        snap = read_offer(self.path)
        public = export_excel(snap.offer, self.tmp / "长报价.xlsx")
        for path, expected in ((self.path, "$8:$9"), (public, "$5:$5")):
            wb = load_workbook(path)
            self.assertEqual(wb.active.print_title_rows, expected)
            self.assertGreater(wb.active.row_breaks.count, 2)
            self.assertLess(wb.active.row_breaks.brk[-1].id, 100)
            wb.close()

    def test_variable_height_partition(self):
        rng = random.Random(166)
        for n in range(1, 300):
            heights = [rng.randint(20, 90) for _ in range(n)]
            cuts = partition(heights, 388, 544, 222)
            self.assertEqual(cuts, sorted(set(cuts)))
            self.assertEqual(cuts[-1], n)
            for start, end in zip([0, *cuts[:-1]], cuts):
                self.assertGreater(end, start)
                self.assertLessEqual(
                    sum(heights[start:end]) + (222 if end == n else 0), 388 if not start else 544
                )

    @unittest.skipUnless(os.name == "nt" or os.environ.get("CAD_EXPORT_CJK_FONT"), "需要可用中文字体")
    def test_pdf_all_pages_and_alternate_format(self):
        import pypdfium2

        from drawing.offers.pdf import pdf_bytes, save_pdf

        self.prepare([product(i) for i in range(80)])
        snap = read_offer(self.path)
        data = pdf_bytes(snap.offer)
        original = save_pdf(data, self.tmp / "客户.pdf")
        other = save_pdf(data, original)
        self.assertNotEqual(original, other)
        self.assertEqual(original.read_bytes(), data)
        with pypdfium2.PdfDocument(data) as pdf:
            self.assertGreater(len(pdf), 2)
            text = []
            for page in pdf:
                tp = page.get_textpage()
                text.append(tp.get_text_bounded())
                self.assertTrue(
                    math.isclose(page.get_height() / page.get_width(), math.sqrt(2), rel_tol=0.001)
                )
                tp.close()
                page.close()
        self.assertEqual("".join(text).count("右侧板"), 80)
        self.assertNotIn("禁止对外", "".join(text))
        self.assertNotIn("TEST-PRIVATE", "".join(text))
        self.assertIn(f"{snap.offer.total:,.2f}", text[-1])
        self.assertIn("客户确认", text[-1])
