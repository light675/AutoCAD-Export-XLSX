# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""CSV / XLSX 统一入口，关注旧版配对、公式、重复项和来源标识。"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook

from desktop_engine import export_to_stage
from desktop_models import Project, source_paths
from drawing.parts_import import LEDGER, PRINT, read_parts
from quote_data import prepare_lines


class PartsImport(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.csv = self.base / "历史记录.csv"
        self.path = self.base / "原单.xlsx"

    def save(self, book):
        book.save(self.path)
        book.close()

    def test_legacy_columns_without_names_or_thickness(self):
        self.csv.write_text(
            "长边(mm),短边(mm),数量,备注/文字,工艺标签\n760,310,3,层板,封边\n", encoding="utf8"
        )
        result = read_parts(self.csv)
        line = prepare_lines(result.rows)[0]
        self.assertEqual(line.action, "待核")
        self.assertEqual(line.size, [760, 310, None])
        self.assertIn("缺名称", line.reason)
        self.assertIn("封边", line.remark)
        self.assertIn("层板", line.remark)

    def test_sheet_selection_and_hidden_tabs(self):
        book = Workbook()
        book.active.title = "第一柜"
        for sheet in (book.active, book.create_sheet("第二柜"), book.create_sheet("测试")):
            sheet.append(["编号", "品名", "规格", "件数"])
            sheet.append([sheet.title, "封板", "100*200*18", 2])
        book["测试"].sheet_state = "hidden"
        self.save(book)
        good, warnings = source_paths([self.path])
        self.assertEqual(good, [self.path])
        self.assertEqual(warnings, [])
        with self.assertRaisesRegex(ValueError, "多张"):
            read_parts(self.path)
        with self.assertRaisesRegex(ValueError, "不可见"):
            read_parts(self.path, "测试")
        self.assertEqual(read_parts(self.path, "第二柜").rows[0]["部件编号"], "第二柜")
        result = export_to_stage(self.path, self.base, Project(worksheet="第一柜"))
        self.assertEqual(result.counts["included"], 1)

    def test_merged_names_but_never_merged_counts(self):
        book = Workbook()
        s = book.active
        s.append(["编号", "名称", "长", "宽", "厚", "件数", "单价"])
        s.append([7, "侧板", 800, 400, 18, 2, 30])
        s.append([8, None, 810, 410, 18, None, 32])
        s["A2"].number_format = "0000"
        s.merge_cells("B2:B3")
        s.merge_cells("F2:F3")
        self.save(book)
        rows = read_parts(self.path).rows
        self.assertEqual(rows[0]["部件编号"], "0007")
        self.assertEqual(rows[1]["部件名称"], "侧板")
        self.assertNotIn("数量", rows[1])
        self.assertEqual(prepare_lines([rows[1]])[0].action, "待核")

    def test_calculated_values_are_not_used_for_costing(self):
        book = Workbook()
        s = book.active
        s.append(["编号", "名称", "长", "宽", "厚", "数量", "单价", "处理"])
        s.append(["A1", "背板", 800, 420, 9, 1, "=12*4", None])
        s.append(["A2", "底板", "=300+20", 420, 18, 1, 120, "计入"])
        s.append(["A3", "封板", 720, 420, 18, 1, 120, "排除"])
        s.append(["A4", "顶板", 730, 420, 18, 1, 120, "待核"])
        s.append(["A5", "待补名称", 730, 420, 18, 1, 120, "计入"])
        s.append(["合计", None, None, None, None, "=SUM(F2:F6)"])
        self.save(book)
        lines = prepare_lines(read_parts(self.path).rows)
        self.assertEqual([line.action for line in lines], ["待核", "待核", "排除", "待核", "待核"])
        self.assertIsNone(lines[0].price)
        self.assertIsNone(lines[1].size[0])
        self.assertIn("缺名称", lines[4].reason)

    def paired(self):
        book = Workbook()
        p = book.active
        p.title = PRINT
        p.append(["序号", "产品名称", "规格尺寸(mm)", None, None, "件数", "数量", "单位", "单价(手填)"])
        p.merge_cells("C1:E1")
        p.append([None, None, "长", "宽", "厚"])
        p.append([1, "顶板", 780, 405, 18, 1, "=C3*D3*F3/1000000", "平方", 100])
        p.append([2, "背板", 1780, 800, 9, 2, "=C4*D4*F4/1000000", "平方", 60])
        ledger = book.create_sheet(LEDGER)
        ledger.append(
            ["对应报价表行", "部件编号", "产品名称", "长(mm)", "宽(mm)", "厚(mm)", "件数", "报价状态"]
        )
        ledger.append([4, "02", "背板", 1780, 800, 9, 2, "冲突/重复待核"])
        ledger.append([3, "01", "顶板", 780, 405, 18, 1, "正常可报价(平方)"])
        return book

    def test_legacy_product_group_and_individual_names(self):
        from drawing.naming.source import inspect_table

        book = Workbook()
        page = book.active
        page.title = PRINT
        page.append(
            ["序号", "产品名称", "分类", "规格尺寸 (mm)", None, None, "件数", "数量", "单位", "单价(手填)"]
        )
        page.append([None, None, None, "长", "宽", "厚"])
        page.append([1, "A01 展示柜", "侧板", 1900, 510, 18, 2, 1.938, "平方", 120])
        page.append([2, None, "底板", 780, 510, 18, 1, 0.3978, "平方", 120])
        page.merge_cells("B3:B4")
        ledger = book.create_sheet(LEDGER)
        ledger.append(
            [
                "对应报价表行",
                "下单日期",
                "构件大类",
                "部件编号",
                "产品名称",
                "分类",
                "长(mm)",
                "宽(mm)",
                "厚(mm)",
                "件数",
                "报价状态",
                "备注",
            ]
        )
        ledger.append(
            [
                3,
                "20250101",
                "柜",
                "A01",
                "A01 展示柜",
                "侧板",
                1900,
                510,
                18,
                2,
                "正常可报价(平方)",
                "20250101 | 前口…",
            ]
        )
        ledger.append(
            [
                4,
                "20250101",
                "柜",
                "A01",
                "A01 展示柜",
                "底板",
                780,
                510,
                18,
                1,
                "正常可报价(平方)",
                "20250101 | 前口封边",
            ]
        )
        self.save(book)
        data = read_parts(self.path)
        lines = prepare_lines(data.rows)
        self.assertEqual([line.name for line in lines], ["侧板", "底板"])
        self.assertEqual([line.action for line in lines], ["待核", "计入"])
        self.assertEqual(lines[1].source["备注/工艺"], "前口封边")
        self.assertIn("20250101 | 前口封边", lines[1].source["原始行"])
        source = inspect_table(self.path)
        self.assertEqual(len(source.rows), 2)
        self.assertEqual({r.name for r in source.rows}, {"侧板", "底板"})
        self.assertFalse(source.missing)

    def test_legacy_rows_link_by_number_not_order(self):
        self.save(self.paired())
        original = self.path.read_bytes()
        imported = read_parts(self.path)
        lines = prepare_lines(imported.rows)
        self.assertEqual(len(lines), 2)
        self.assertEqual([line.pieces for line in lines], [1, 2])
        self.assertEqual([line.price for line in lines], [100, 60])
        self.assertEqual([line.action for line in lines], ["计入", "待核"])
        self.assertTrue(any("缺省值" in note for note in imported.warnings))
        self.assertEqual(self.path.read_bytes(), original)

    def test_duplicate_link_or_orphan_print_record(self):
        book = self.paired()
        book[LEDGER]["A2"] = 3
        self.save(book)
        with self.assertRaisesRegex(ValueError, "重复"):
            read_parts(self.path)
        book = self.paired()
        book[LEDGER].delete_rows(2, 1)
        self.save(book)
        with self.assertRaisesRegex(ValueError, "未关联"):
            read_parts(self.path)

    def test_v2_round_trip_renamed_rows_never_duplicated(self):
        self.csv.write_text(
            "编号,名称,长,宽,厚,件数,单价,处理\nA,侧板,800,410,18,2,90,计入\n"
            "A,封板,800,30,18,1,250,排除\nB,门板,760,400,18,1,,待核\n",
            encoding="utf8",
        )
        export = export_to_stage(self.csv, self.base, Project())
        path = self.base / export.workbook
        rows = read_parts(path)
        lines = prepare_lines(rows.rows)
        self.assertEqual(len(lines), 3)
        self.assertEqual([line.action for line in lines], ["计入", "排除", "待核"])
        self.assertEqual([line.code for line in lines], ["A", "A", "B"])
        self.assertTrue(any("单价" in note for note in rows.warnings))
        self.assertEqual(lines[0].price, 90)

    def test_verified_rate_links_and_overrides(self):
        from openpyxl import load_workbook

        from drawing.quote_template import RATES

        self.csv.write_text(
            "编号,名称,长,宽,厚,件数,单价,单位\nB02,左侧板,800,410,18,2,,平方\n"
            "B03,底板,800,410,18,1,22,件\nT04,门板,760,400,18,1,,件\n",
            encoding="utf8",
        )
        first = export_to_stage(self.csv, self.base, Project(prices={"平方": 150, "件": 0}))
        self.assertEqual(first.counts["subtotal_cents"], 12040)
        source = self.base / first.workbook
        second = export_to_stage(source, self.base, Project(prices={"平方": 999, "件": 999}))
        self.assertEqual(second.counts["subtotal_cents"], 12040)
        self.assertEqual(second.counts["included"], 3)
        book = load_workbook(self.base / second.workbook)
        self.assertEqual(book[RATES]["B5"].value, 150)
        self.assertEqual(book[RATES]["D6"].value, 0)
        self.assertEqual(book[PRINT]["J11"].value, 22)
        self.assertEqual(book[PRINT]["J10"].data_type, "f")
        book[PRINT]["J10"] = "=40+10"
        book[RATES]["D6"] = "=25*3"
        self.save(book)
        modified = prepare_lines(read_parts(self.path).rows)
        self.assertEqual([line.action for line in modified], ["待核", "计入", "待核"])

    def test_duplicates_do_not_disappear_due_to_source_row(self):
        book = Workbook()
        s = book.active
        s.append(["编号", "名称", "规格", "件数", "单价"])
        for _ in range(2):
            s.append(["A", "背板", "800×410×9", 1, 120])
        self.save(book)
        result = export_to_stage(self.path, self.base, Project())
        self.assertEqual(result.counts["pending"], 2)
        self.assertIn("XLSX 存在相同明细", {i["问题类型"] for i in result.issues})
