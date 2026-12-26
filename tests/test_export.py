# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

import csv
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import ezdxf
from openpyxl import load_workbook
from openpyxl.formula.tokenizer import Tokenizer

import csv_to_quote_xlsx as quote
from export_cli import run
from export_factory_csv import write_csv
from quote_data import prepare_lines, read_csv
from review_groups import REVIEW


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "示例_1_最新定稿下料表.csv"
        self.rows = [
            {
                "部件编号": "001",
                "部件名称": "侧板",
                "长(mm)": "2m",
                "宽(mm)": "500",
                "厚(mm)": "18",
                "数量": "两件",
            },
            {
                "部件编号": "001",
                "部件名称": "层板",
                "长(mm)": "800",
                "宽(mm)": "30cm",
                "厚(mm)": "18",
                "数量": "1",
            },
            {
                "部件编号": "B07",
                "部件名称": "线条",
                "长(mm)": 300,
                "宽(mm)": 40,
                "厚(mm)": 15,
                "数量": 4,
                "单位": "米",
                "单价": "0",
                "版本状态": "同日多框冲突(待核)",
                "备注/工艺": "背面开槽",
            },
        ]
        self.write_input()

    def write_input(self):
        headers = list(dict.fromkeys(k for row in self.rows for k in row))
        write_csv(self.path, headers, self.rows)

    def test_encodings_normalized_headers_and_leading_zero(self):
        for sep, encoding in [(";", "gb18030"), ("\t", "utf-16"), (",", "utf-8-sig")]:
            with self.subTest(encoding=encoding):
                data = io.StringIO()
                writer = csv.writer(data, delimiter=sep)
                writer.writerow(["编号", " 板件名称 ", "长度（mm）", "Width", "T", "Qty", "单价（元）", "单位"])
                writer.writerow(["0017", "柜门", "1,200", "40cm", "16", "十二片", "0", "㎡"])
                self.path.write_bytes(data.getvalue().encode(encoding))
                line = prepare_lines(read_csv(self.path))[0]
                self.assertEqual(line.code, "0017")
                self.assertEqual(line.size, [1200, 400, 16])
                self.assertEqual(line.unit, "平方")
                self.assertEqual(line.pieces, 12)
                self.assertEqual(line.price, 0)
                self.assertEqual(line.action, "计入")

    def test_bad_headers_and_missing_data(self):
        self.path.write_text("长度,数量\n23,2", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "缺少列"):
            read_csv(self.path)
        self.path.write_text("名称,长,宽,数量\n", encoding="utf8")
        self.assertIsNone(quote.convert_csv_to_xlsx(self.path))
        self.path.write_text("名称,长,宽,数量\n侧板,1,200,300,2", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "列数"):
            read_csv(self.path)

    def test_review_reasons_and_exclusions(self):
        base = self.rows[0]
        for field, val in [
            ("数量", "nan"),
            ("数量", "0"),
            ("数量", "-3"),
            ("长(mm)", "?"),
            ("厚(mm)", ""),
            ("单价", "-9.5"),
            ("数量来源", "未写默认1"),
            ("疑似待复核/提示", "待确认"),
            ("版本状态", "同日多框冲突(待核)"),
            ("类别", "疑似整柜外廓"),
            ("部件编号", ""),
            ("单位", "不详"),
            ("部件名称", ""),
        ]:
            with self.subTest(field=field, value=val):
                line = prepare_lines([{**base, field: val}])[0]
                self.assertEqual(line.action, "待核")
                self.assertTrue(line.reason)
        for status in [
            "历史旧版(已被新版替代)",
            "作废",
            "同日重复框(已去重)",
            "汇总表参考",
            "框外候选(未计入)",
        ]:
            self.assertEqual(prepare_lines([dict(base, 版本状态=status)])[0].action, "排除")

    def test_workbook_structure_labels_formula_references_and_print(self):
        output = quote.convert_csv_to_xlsx(self.path)
        self.assertEqual(output.name, "示例_定制产品报价表.xlsx")
        with ZipFile(output) as z:
            self.assertIsNone(z.testzip())
        wb = load_workbook(output)
        self.assertEqual(wb.sheetnames, [quote.QUOTE, quote.SUMMARY, quote.LEDGER, quote.RATES])
        main = wb.active
        self.assertEqual(main.freeze_panes, "C10")
        self.assertEqual(main.print_title_rows, "$8:$9")
        self.assertEqual(main.page_setup.fitToWidth, 1)
        self.assertEqual(main["B10"].value, "001")
        self.assertEqual(main["D10"].value, 2000)
        self.assertEqual(main["E11"].value, 300)
        self.assertEqual(main["J12"].value, 0)
        self.assertIn("B10:B11", main.merged_cells)
        self.assertEqual(main["M12"].value, "待核")
        self.assertIn("M12", main["K12"].value)
        self.assertGreaterEqual(main.data_validations.count, 4)
        ledger = wb[quote.LEDGER]
        self.assertTrue(ledger.auto_filter.ref.endswith("AB7"))
        self.assertEqual(ledger["A5"].hyperlink.location, "'报价表（打印版）'!M10")
        self.assertEqual(ledger["O7"].value.count("$M$12"), 2)
        for r in range(10, 13):
            self.assertIn(f'I{r}="米"', main[f"H{r}"].value)
            self.assertIn(f"D{r}*G{r}/1000", main[f"H{r}"].value)
            self.assertIn(f"K{r}", main[f"L{r}"].value if r != 11 else main["L10"].value)
        self.assertIn("分类单价", main["J10"].value)
        self.assertIn('"计入"', main["H13"].value)
        self.assertIn("K13+K18", main["K19"].value)
        self.assertEqual(wb[quote.SUMMARY]["B6"].value, "='报价表（打印版）'!K19")
        self.assertEqual(len(wb[quote.SUMMARY]._charts), 1)
        for ws in wb:
            for row in ws:
                for cell in row:
                    if cell.data_type == "f":
                        self.assertNotIn("#REF!", cell.value)
                        self.assertTrue(Tokenizer(cell.value).items)
        wb.close()

    def test_picker_cancel_and_multiselect(self):
        with patch("export_cli.choose_files", return_value=[]):
            self.assertEqual(run("all", ["--choose"]), 0)
            self.assertFalse(list(self.root.glob("*.xlsx")))
        with patch("export_cli.choose_files", return_value=[self.path, self.path]):
            self.assertEqual(run("all", ["--choose", "-o", str(self.root / "结果")]), 0)
            self.assertEqual(len(list((self.root / "结果").glob("*.xlsx"))), 1)
        with patch("export_cli.choose_files", side_effect=ImportError("tkinter")):
            self.assertEqual(run("all", ["--choose"]), 1)

    def test_reject_conflicting_unit_headers_and_invalid_quantities(self):
        self.path.write_text("编号,名称,长(mm),长度(cm),宽,厚,数量\n001,层板,900,100,300,18,2", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "尺寸"):
            read_csv(self.path)
        for value in ("1.5", "2-3", "2至3", "一百二"):
            row = dict(self.rows[0], 数量=value)
            self.assertEqual(prepare_lines([row])[0].action, "待核")

    def test_external_text_is_literal(self):
        for row in self.rows:
            row["客户姓名"] = "=1+2"
        self.rows[0].update({"部件名称": "=1+1", "备注/工艺": "=2+2", "原始行": "#REF!"})
        self.write_input()
        self.assertIn("'=1+1", self.path.read_text(encoding="utf-8-sig"))
        out = self.root / "literal.xlsx"
        quote.create_workbook(self.path, self.rows, out)
        wb = load_workbook(out)
        for address in ("C10", "N10", "C4"):
            self.assertEqual(wb.active[address].data_type, "s")
            self.assertTrue(wb.active[address].value.startswith("="))
        self.assertEqual(wb[quote.LEDGER]["S5"].data_type, "s")
        wb.close()

    def test_config_keeps_text_bank_account_and_long_note(self):
        cfg = dict(
            quote.DEFAULT_CONFIG,
            bank_acct="0001234567890123456789",
            factory_name="测试工厂",
            pay_terms="测试条款",
        )
        self.rows[0]["备注/工艺"] = "长备注" * 40
        out = self.root / "configured.xlsx"
        with patch.object(quote, "load_config", return_value=(cfg, None)):
            quote.create_workbook(self.path, self.rows, out)
        wb = load_workbook(out)
        self.assertEqual(wb.active["J4"].value, "测试工厂")
        self.assertEqual(wb.active["C21"].value, cfg["bank_acct"])
        self.assertIn("见台账", wb.active["N10"].value)
        self.assertEqual(wb[quote.LEDGER]["P5"].value, "长备注" * 40)
        self.assertGreater(wb.active.row_dimensions[10].height, 25)
        wb.close()

    def test_directory_and_file_batch_handles_failures_and_repeated_runs(self):
        self.assertEqual(run("xlsx", [str(self.root)]), 0)
        output = self.root / quote.quote_name(self.path)
        first = output.read_bytes()
        self.assertEqual(run("all", [str(self.root / "missing.csv"), str(self.path), str(self.path)]), 1)
        self.assertEqual(output.read_bytes(), first)
        self.assertEqual(len(list(self.root.glob("*.xlsx"))), 2)

    def test_one_click_exports_nonquote_workbook_and_rejects_wrong_type(self):
        doc = ezdxf.new()
        doc.modelspace().add_text("仅有图纸说明")
        path = self.root / "中文 文件.DXF"
        doc.saveas(path)
        (self.root / "图纸.dwf").write_bytes(b"test")
        self.assertEqual(run("all", [str(self.root / "图纸.dwf"), str(path)]), 1)
        result = next(self.root.rglob("*_图纸清单.xlsx"))
        wb = load_workbook(result)
        self.assertIn("图纸文字", wb.sheetnames)
        self.assertNotIn(quote.QUOTE, wb.sheetnames)
        self.assertEqual(wb["图纸文字"]["A5"].value, "仅有图纸说明")
        wb.close()
        self.assertEqual(run("all", [str(path)]), 0)
        self.assertEqual(len(list(self.root.rglob("*_图纸清单.xlsx"))), 2)

    def test_one_click_reads_dxf_and_never_reuses_other_csv(self):
        path = self.root / "示例.dxf"
        doc = ezdxf.new("R2010")
        doc.modelspace().add_mtext("B01 横条 900×90×15=4件")
        doc.saveas(path)
        before = path.read_bytes()
        self.assertEqual(run("all", ["-o", str(self.root / "out"), str(self.root)]), 0)
        wb = load_workbook(next(self.root.rglob("*_定制产品报价表.xlsx")))
        self.assertEqual(wb.active["G10"].value, 4)
        self.assertEqual(wb.active["M10"].value, "待核")
        self.assertEqual(path.read_bytes(), before)
        wb.close()

    def test_single_spec_column_and_per_column_dimension_units(self):
        self.path.write_text(
            "sep=;\n编号;名称;规格尺寸;数量\n0003;门板;宽30cm×厚16mm×长1.2m;两片\n"
            "T02;台面;1200×500×25=3;\nD01;背板;900×500×8=4;2\n"
            "X01;线条;900×500;\nX02;电器;W600×D300×H900;1\n",
            encoding="utf-8-sig",
        )
        data = {line.code: line for line in prepare_lines(read_csv(self.path))}
        self.assertEqual(data["0003"].size, [1200, 300, 16])
        self.assertEqual(data["0003"].action, "计入")
        self.assertEqual(data["T02"].pieces, 3)
        self.assertEqual(data["D01"].action, "待核")
        self.assertIn("数量列不符", data["D01"].reason)
        self.assertIn("900×500", data["X01"].source["原始行"])
        self.assertEqual(data["X01"].action, "待核")
        self.assertEqual(data["X02"].action, "待核")
        self.path.write_text(
            "编号,名称,长度(m),宽度（厘米）,厚(mm),数量\n0003,侧板,1.8,56,18,3\n", encoding="utf-8"
        )
        self.assertEqual(prepare_lines(read_csv(self.path))[0].size, [1800, 560, 18])

    def test_review_links_groups_not_needing_extra_checks(self):
        rows = [dict(self.rows[0], 图框ID=frame, 版本状态="同日多框冲突(待核)") for frame in ("F01", "F02")]
        rows += [dict(self.rows[0], 部件编号="", 图框ID=frame) for frame in ("F03", "F04")]
        rows += [dict(self.rows[0], 部件编号="", 图框ID="F05", 数量来源="未写默认1")]
        path = self.root / "review.xlsx"
        quote.create_workbook(self.path, rows, path)
        wb = load_workbook(path)
        groups = wb[REVIEW]
        self.assertEqual(groups.max_row, 8)
        self.assertEqual(groups["B5"].value, groups["B6"].value)
        self.assertNotEqual(groups["B5"].value, groups["B7"].value)
        self.assertEqual(groups["C8"].value, "明细相同")
        self.assertIn("COUNTIFS", groups["K8"].value)
        self.assertEqual(groups["L6"].hyperlink.location, "'报价表（打印版）'!M11")
        for n in range(10, 14):
            self.assertIn(f'"R{n - 9:03d}"', wb.active[f"M{n}"].value)
            self.assertIn("IFERROR", wb.active[f"M{n}"].value)
        self.assertEqual(wb.active["M14"].value, "待核")
        self.assertEqual(wb.active["L2"].hyperlink.location, "'分组复核'!A1")
        wb.close()
