# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""验证内表核价、撤销以及公开客户单与内部副本之间的一致性。"""

from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

from csv_to_quote_xlsx import create_workbook
from desktop_models import Project
from drawing.offers.pricing import Pricing
from drawing.offers.reader import read_offer
from drawing.offers.save_pricing import save_pricing
from drawing.pipeline import export_to_stage
from drawing.quote_template import LEDGER, PRINT, RATES
from drawing.xlsx_xml import TAG, parse, sheet_paths
from review_groups import REVIEW


class PricingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        result = export_to_stage(None, self.root, Project(company="示范企业"))
        self.path = self.root / result.workbook
        self.out = self.root / "内部另存.xlsx"

    def modify(self, operation):
        wb = load_workbook(self.path)
        operation(wb)
        wb.save(self.path)
        wb.close()

    def test_blank_prices_and_zero_differ(self):
        s = Pricing.open(self.path)
        self.assertEqual(len(s.calc.errors), 3)
        with self.assertRaises(ValueError):
            s.preview()
        self.assertEqual(s.change(RATES, 4, 1, "0"), 1)
        self.assertEqual(s.fill_missing("平方", "１０.２５"), 4)
        self.assertEqual(s.fill_missing("平方", "4"), 0)
        self.assertEqual(s.price(9), "0")
        self.assertEqual(s.calc.items[9].amount, 0)
        self.assertEqual(s.price(13), "10.25")
        self.assertEqual(s.preview().offer.products, 3)
        self.assertEqual(s.calc.counts["待核"], 5)
        copy = save_pricing(s, self.out)
        self.assertEqual(s.preview().offer, read_offer(copy).offer)

    def test_group_comparison_and_state_protection(self):
        s = Pricing.open(self.path)
        s.fill_missing("平方", "10")
        s.change(REVIEW, 4, 9, "计入")
        with self.assertRaisesRegex(ValueError, "已选择"):
            s.change(REVIEW, 5, 9, "计入")
        self.assertEqual(s.calc.states[12], "待核")
        self.assertEqual(s.calc.states[11], "计入")
        self.assertIn(11, s.groups)
        with self.assertRaises(ValueError):
            s.change(PRINT, 11, 12, "排除")
        s.change(REVIEW, 4, 9, "排除")
        s.change(REVIEW, 5, 9, "计入")
        s.change(PRINT, 14, 12, "计入")
        copy = save_pricing(s, self.out)
        self.assertEqual(read_offer(copy).offer.products, 5)
        self.assertEqual(Pricing.open(copy).calc, s.calc)
        self.assertEqual(Pricing.open(copy).groups, s.groups)

    def test_switch_units_and_override_undo(self):
        s = Pricing.open(self.path)
        s.fill_missing("平方", "80")
        s.change(PRINT, 9, 9, "60")
        self.assertEqual(s.price(9), "60")
        self.assertEqual(s.price(10), "80")
        s.change(PRINT, 9, 8, "米")
        self.assertEqual(s.price(9), "")
        s.fill_missing("米", "30")
        self.assertEqual(s.price(9), "30")
        s.change(PRINT, 9, 9, "29")
        s.change(PRINT, 9, 9, "")
        self.assertEqual(s.price(9), "30")
        s.undo()
        self.assertEqual(s.price(9), "29")
        s.redo()
        self.assertEqual(s.price(9), "30")
        while s.history:
            s.undo()
        self.assertFalse(s.edits)
        self.assertEqual(s.calc, Pricing.open(self.path).calc)
        s.change(PRINT, 9, 9, "90")
        self.assertFalse(s.future)
        temp = save_pricing(s, self.out)
        second = Pricing.open(temp)
        self.assertNotIn(9, second.links)
        second.change(PRINT, 9, 8, "套")
        self.assertEqual(second.price(9), "")
        self.assertTrue(second.calc.errors)

    def test_fee_area_quantity_name_and_rounding(self):
        s = Pricing.open(self.path)
        s.fill_missing("平方", "8.25")
        s.change(PRINT, 9, 3, "1500")
        s.change(PRINT, 9, 4, "460")
        s.change(PRINT, 9, 6, "3")
        s.change(PRINT, 9, 2, "客厅侧板")
        s.change(PRINT, 10, 12, "排除")
        s.change(PRINT, 13, 12, "排除")
        end = s.data.end
        s.change(PRINT, end + 1, 9, "12")
        s.change(PRINT, end + 2, 7, "2")
        s.change(PRINT, end + 2, 9, "45")
        s.change(PRINT, end + 3, 0, "开孔")
        s.change(PRINT, end + 3, 9, "6.25")
        self.assertIn(end + 3, s.calc.errors)
        s.change(PRINT, end + 3, 7, "3")
        self.assertEqual(s.calc.area, Decimal("2.07"))
        self.assertEqual(s.calc.total, Decimal("150.67"))
        original = self.path.read_bytes()
        path = save_pricing(s, self.path)
        self.assertNotEqual(path, self.path)
        self.assertEqual(self.path.read_bytes(), original)
        result = read_offer(path)
        self.assertEqual(result.offer, s.preview().offer)
        self.assertEqual(result.offer.items[0].name, "客厅侧板")
        with ZipFile(self.path) as before, ZipFile(path) as after:
            self.assertEqual(set(before.namelist()), set(after.namelist()))
            targets = set(sheet_paths(before).values())
            for filename in before.namelist():
                if filename not in targets | {"xl/workbook.xml"}:
                    self.assertEqual(before.read(filename), after.read(filename))
            self.assertEqual(
                parse(after.read("xl/workbook.xml")).find(TAG + "calcPr").get("fullCalcOnLoad"), "1"
            )
        wb = load_workbook(path)
        self.assertEqual(wb[LEDGER]["F5"].value, "客厅侧板")
        self.assertEqual(wb[PRINT]["J10"].data_type, "f")
        self.assertIn(f"A{end + 4}:B{end + 4}", {str(cell) for cell in wb[PRINT].merged_cells.ranges})
        wb.close()

    def test_reject_invalid_and_wrong_cells(self):
        s = Pricing.open(self.path)
        for key in [
            (PRINT, 9, 10),
            (PRINT, 9, 0),
            (PRINT, 9, 7),
            (PRINT, 9, 1),
            (PRINT, s.data.end + 1, 7),
            (PRINT, -1, 9),
            (RATES, 4, 0),
            (LEDGER, 4, 5),
            (REVIEW, 4, 10),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                s.change(*key, "10")
        for j, value in [
            (9, "-1"),
            (9, "=1+1"),
            (9, "1E2"),
            (9, "NaN"),
            (9, "1.0000001"),
            (6, "1.2"),
            (6, "0"),
            (2, "=公式"),
            (12, "确认"),
            (8, "公分"),
            (3, "0"),
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                s.change(PRINT, 9, j, value)
        self.assertFalse(s.edits)
        with self.assertRaises(ValueError):
            save_pricing(s, self.out)
        self.assertFalse(self.out.exists())

    def test_stale_book_and_protected_sheet_stop_copy(self):
        s = Pricing.open(self.path)
        s.fill_missing("平方", "20")
        self.modify(lambda wb: setattr(wb[RATES].protection, "sheet", True))
        with self.assertRaisesRegex(ValueError, "重新读取"):
            save_pricing(s, self.out)
        s = Pricing.open(self.path)
        s.fill_missing("平方", "20")
        with self.assertRaisesRegex(ValueError, "保护"):
            save_pricing(s, self.out)
        self.assertFalse(self.out.exists())

    def test_name_blank_and_pending_only(self):
        record = {
            "部件编号": "B001",
            "部件名称": "",
            "长(mm)": "500",
            "宽(mm)": "350",
            "厚(mm)": "18",
            "数量": "2",
            "单位": "平方",
        }
        create_workbook(self.root / "基础.csv", [record], self.path, project=Project())
        s = Pricing.open(self.path)
        s.change(PRINT, 9, 2, "示例板件")
        s.fill_missing("平方", "10")
        self.assertFalse(s.calc.items)
        with self.assertRaises(ValueError):
            s.preview()
        partial = save_pricing(s, self.out)
        s = Pricing.open(partial)
        self.assertEqual(s.evidence(9, 5), "示例板件")
        s.change(PRINT, 9, 12, "计入")
        final = save_pricing(s, self.out)
        self.assertNotEqual(final, partial)
        self.assertEqual(read_offer(final).offer.total, Decimal("3.50"))
