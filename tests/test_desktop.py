# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""桌面导出逻辑独立于 Qt，使用现场生成的匿名图纸和下料表。"""

import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import ezdxf
from openpyxl import load_workbook
from PIL import Image, PngImagePlugin

from csv_to_quote_xlsx import QUOTE, RATES
from desktop_engine import ExportFolder, export_to_stage
from desktop_models import (
    DEMO_NAME,
    PROFILE_FIELDS,
    Project,
    read_profile,
    save_profile,
    source_paths,
)


class DesktopExportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "输出 文件"
        self.source = self.root / "客户 下料.csv"
        self.logo = self.root / "标志.png"
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", "private-metadata")
        Image.new("RGB", (120, 90), (0, 120, 110)).save(self.logo, pnginfo=info)

    def run_file(self, source, project):
        folder = ExportFolder(self.output)
        try:
            result = export_to_stage(source, folder.path, project)
            folder.finish(result)
        finally:
            folder.close()
        return result

    def book(self, result):
        book = load_workbook(Path(result.folder) / result.workbook)
        self.addCleanup(book.close)
        return book

    def assert_logo(self, result):
        with ZipFile(Path(result.folder) / result.workbook) as workbook:
            images = [name for name in workbook.namelist() if name.startswith("xl/media/")]
            self.assertEqual(len(images), 1)
            image = workbook.read(images[0])
            self.assertNotIn(b"private-metadata", image)
            with Image.open(io.BytesIO(image)) as logo:
                self.assertLessEqual(logo.width, 700)
                self.assertEqual(logo.getpixel((0, 0))[-1], 0)

    def test_embedded_drawing_and_second_export(self):
        request = Project(
            company="示例家居",
            customer="客户甲",
            project="玄关",
            company_phone="01234",
            customer_phone="0088",
            contact="业务员",
            address="示例路",
            logo=str(self.logo),
            prices={"平方": 108.25, "米": 0},
            note="样例备注",
        )
        result = self.run_file(None, request)
        self.assertEqual(result.filename, DEMO_NAME)
        self.assertEqual(result.counts["subtotal_cents"], 17937)
        self.assertTrue((Path(result.folder) / DEMO_NAME).exists())
        self.assertGreater(len(list((Path(result.folder) / "CSV").glob("*.csv"))), 2)
        self.assertEqual(
            [result.counts[k] for k in ("total", "included", "pending", "outside", "high")], [8, 3, 5, 1, 1]
        )
        self.assertIn("同编号尺寸或工艺不一", {r["问题类型"] for r in result.issues})
        self.assertEqual(result.previews["下料明细"][2], 8)
        book = self.book(result)
        self.assertEqual(book[QUOTE]["C4"].value, "客户甲")
        self.assertEqual(book[QUOTE]["J4"].value, "示例家居")
        self.assertEqual(book[QUOTE]["C5"].value, "0088")
        self.assertEqual(book[QUOTE]["C6"].value, "示例路")
        self.assertEqual(book[RATES]["B5"].value, 108.25)
        self.assertEqual(book[RATES]["C5"].value, 0)
        overview = book["项目与核查概览"]
        self.assertEqual(overview["B8"].value, "样例备注")
        self.assertEqual(overview["A12"].value, 1)
        self.assertEqual(overview["G12"].value, 5)
        self.assertIn(QUOTE, overview["A18"].hyperlink.location)
        self.assert_logo(result)
        marker = Path(result.folder) / "edited.txt"
        marker.write_text("keep")
        second = self.run_file(None, Project(save_csv=False))
        self.assertTrue(second.folder.endswith("_2"))
        self.assertNotIn("subtotal_cents", second.counts)
        self.assertEqual(second.counts["unpriced"], 3)
        self.assertEqual(marker.read_text(), "keep")
        self.assertFalse((Path(second.folder) / "CSV").exists())
        self.assertFalse(list(self.output.glob(".cad-work-*")))

    def test_fields_are_text_and_company_config_is_opt_in(self):
        profile = self.root / "cfg" / "company.json"
        request = Project(
            company="=1+2",
            customer="某客户",
            address="私有地址",
            note="私有备注",
            contact="供货人",
            project="=5*10",
            customer_phone="0012",
            title="=SUM(1,2)",
        )
        self.assertEqual(read_profile(profile), {})
        save_profile(profile, request)
        self.assertEqual(set(read_profile(profile)), set(PROFILE_FIELDS))
        self.assertNotIn("某客户", profile.read_text(encoding="utf-8"))
        self.assertNotIn("私有", profile.read_text(encoding="utf-8"))
        profile.write_text(json.dumps({"company": "公司", "customer": "忽略", "logo": 123}), encoding="utf-8")
        self.assertEqual(read_profile(profile), {"company": "公司"})
        profile.write_text("[]", encoding="utf-8")
        with self.assertRaises(ValueError):
            read_profile(profile)
        self.source.write_text("编号,名称,规格,数量\n001,=1+3,800x400x18,2", encoding="utf-8")
        book = self.book(self.run_file(self.source, request))
        for sheet, addr, value in [
            (QUOTE, "J4", "=1+2"),
            (QUOTE, "A1", "=SUM(1,2)"),
            (QUOTE, "C10", "=1+3"),
            ("项目与核查概览", "A1", "=5*10"),
        ]:
            cell = book[sheet][addr]
            self.assertEqual(cell.value, value)
            self.assertEqual(cell.data_type, "s")

    def test_unmatched_customer_rotation_stock_and_price_precedence(self):
        self.source.write_text(
            "客户,编号,名称,规格,数量,单价\n甲,001,左板,1220×2440×18,2,0\n"
            "甲,002,层板,1300×1400×18,2,\n甲,003,顶板,2441×400×18,1,12.5\n",
            encoding="gb18030",
        )
        original = self.source.read_bytes()
        result = self.run_file(
            self.source, Project(customer="乙", sheet_size=(2440, 1220), prices={"平方": 141})
        )
        self.assertEqual(result.counts["high"], 1)
        self.assertEqual(result.counts["included"], 1)
        self.assertEqual(result.counts["pending"], 2)
        self.assertEqual(
            {i["对象/编号"] for i in result.issues if i["问题类型"] == "超出所选板材尺寸"}, {"002", "003"}
        )
        book = self.book(result)
        self.assertEqual(book[QUOTE]["J10"].value, 0)
        self.assertEqual(book[QUOTE]["J12"].value, 12.5)
        self.assertEqual(book[QUOTE]["M11"].value, "待核")
        self.assertEqual(book["项目与核查概览"]["B7"].value, "甲")
        self.assertEqual(book["项目与核查概览"]["B4"].value, "乙")
        self.assertEqual(self.source.read_bytes(), original)

    def test_preview_rounds_each_line_respects_zero_and_skips_pending(self):
        self.source.write_text(
            "编号,名称,规格,数量,单位,单价\n"
            "01,层板,500*500*18,1,平方,4.02\n"
            "02,收边,1500*20*10,2,米,\n"
            "03,件,20*20*12,3,件,\n"
            "04,零价,20*20*12,3,件,0\n"
            "05,待确认,20*20*12,0,件,800\n",
            encoding="utf-8",
        )
        result = self.run_file(self.source, Project(prices={"平方": 100, "米": 5, "件": 0.25}))
        self.assertEqual(result.counts["subtotal_cents"], 1676)
        self.assertEqual(result.counts["unpriced"], 0)
        headers, rows, _ = result.previews["下料明细"]
        self.assertEqual([r[headers.index("计入金额")] for r in rows], ["1.01", "15.00", "0.75", "0.00", ""])
        self.source.write_text("编号,名称,规格,数量,单位,单价\n05,待确认,20*20*12,0,件,800\n", encoding="utf-8")
        self.assertNotIn("subtotal_cents", self.run_file(self.source, Project()).counts)

    def test_duplicate_rows_held_and_invalid_price_reported(self):
        self.source.write_text(
            "编号,名称,规格,数量,单价\n01,侧板,699*399*18,1,300\n"
            "01,侧板,699*399*18,1,300\n01,底板,699*399*18,1,300\n"
            "02,层板,800*500*18,2,-3\n03,背板,860*300*9,2,\n",
            encoding="utf8",
        )
        result = self.run_file(self.source, Project())
        self.assertEqual(result.counts["pending"], 3)
        self.assertEqual(result.counts["included"], 2)
        self.assertEqual(result.counts["info"], 1)
        self.assertIn("CSV 存在相同明细", {r["问题类型"] for r in result.issues})
        self.assertTrue(any("核对单价" in r["详细说明"] for r in result.issues))

    def test_ambiguous_pairs_keep_locations_and_never_enter_quote(self):
        path = self.root / "二项规格.dxf"
        doc = ezdxf.new()
        space = doc.modelspace()
        for i, raw in enumerate(('55" TV(1280×720)', "收边条 125*20=2", "B12 层板 680×350，厚18mm=2")):
            space.add_text(raw, dxfattribs={"insert": (30, 100 - i * 13), "height": 10})
        doc.saveas(path)
        result = self.run_file(path, Project())
        book = self.book(result)
        self.assertEqual(result.counts["pairs"], 2)
        self.assertEqual(result.counts["total"], 1)
        self.assertEqual(result.counts["included"], 0)
        rows = list(book["二项尺寸核对"].iter_rows(min_row=5, values_only=True))
        self.assertEqual({r[-1] for r in rows}, {100, 87})
        self.assertEqual({r[0] for r in rows}, {"疑似设备外形", "疑似线条或板件"})
        self.assertEqual({r[3] for r in rows}, {None, 2})
        self.assertIn("二项尺寸核对", result.previews)
        self.assertTrue(list((Path(result.folder) / "CSV").glob("*_11_二项尺寸核对.csv")))

    def test_no_parts_is_a_list_not_a_quote(self):
        path = self.root / "仅文字.dxf"
        doc = ezdxf.new()
        doc.modelspace().add_text("室内装修设计说明")
        doc.saveas(path)
        result = self.run_file(path, Project(company="甲", logo=str(self.logo)))
        book = self.book(result)
        self.assertNotIn(QUOTE, book.sheetnames)
        self.assertIn("图纸文字", book.sheetnames)
        self.assertEqual(book["项目与核查概览"]["F4"].value, "甲")
        self.assertEqual(result.counts["total"], 0)
        self.assert_logo(result)
        with self.assertRaisesRegex(ValueError, "布局不存在"):
            self.run_file(path, Project(layouts=("不存在",)))

    def test_input_filter_and_no_partial_outputs(self):
        path = self.root / "工程图.DXF"
        path.write_bytes(b"")
        self.source.write_text("名称,规格", encoding="utf-8")
        sub = self.root / "子目录"
        sub.mkdir()
        (sub / "忽略.dxf").touch()
        files, notes = source_paths(
            [str(self.root), str(path), self.root / "工程.dwf", self.source, self.root / "未知.dxf"]
        )
        self.assertEqual(files, [path, self.source])
        self.assertEqual(len(notes), 2)
        for f, error in ((path, "文件为空"), (self.source, "只有表头")):
            with self.assertRaisesRegex(ValueError, error):
                self.run_file(f, Project())
        bad = self.root / "bad.png"
        bad.write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "标志无法读取"):
            self.run_file(None, Project(logo=str(bad)))
        self.assertEqual(list(self.output.iterdir()), [])
        for request in (
            Project(sheet_size=(2440, 0)),
            Project(unit="bad"),
            Project(prices={"米": float("nan")}),
            Project(prices={"平方": -0.01}),
            Project(logo=str(self.root / "gone.png")),
        ):
            with self.assertRaises(ValueError):
                request.validate()
