# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只用程序生成的几何与虚构记录做回归，不需要客户图纸。"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import ezdxf
from openpyxl import load_workbook

from dxf_reader import scan_layout
from export_cli import run
from export_factory_csv import build_tables, process_dxf
from quote_data import prepare_lines


def add_table(doc, rows, split=301, columns=None):
    """在合成图中写真实的 ACAD_TABLE 标签，避免测试依赖外部 CAD 文件。"""
    from ezdxf.entities import factory
    from ezdxf.lldxf.extendedtags import ExtendedTags

    tags = [
        (0, "ACAD_TABLE"),
        (100, "AcDbEntity"),
        (8, "明细"),
        (100, "AcDbBlockReference"),
        (2, "*T1"),
        (10, 20),
        (20, 30),
        (30, 0),
        (100, "AcDbTable"),
        (280, 0),
        (91, len(rows)),
        (92, columns or len(rows[0])),
    ]
    for row in rows:
        for value in row:
            tags += [(301, "CELL_VALUE"), (302, value)] if split == 301 else [(171, 1), (1, value)]
    raw = "".join(f"{code}\n{value}\n" for code, value in tags)
    entity = factory.load(ExtendedTags.from_text(raw), doc)
    doc.modelspace().add_entity(entity)
    return entity


def text(space, value, x, y, layer="0"):
    return space.add_text(value, dxfattribs={"insert": (x, y), "height": 10, "layer": layer})


def frame(space, x, note, date="2025.3.2", client="客户甲", layer="图框"):
    points = [(x, 0), (x + 1000, 0), (x + 1000, 600), (x, 600)]
    space.add_lwpolyline(points, close=True, dxfattribs={"layer": layer})
    text(space, "客户姓名：" + client, x + 400, 635)
    if date:
        text(space, "下单日期：" + date, x + 80, 635)
    return space.add_mtext(note, dxfattribs={"insert": (x + 30, 400), "char_height": 12})


class DrawingTests(unittest.TestCase):
    def setUp(self):
        self.doc = ezdxf.new("R2010", units=4)
        self.m = self.doc.modelspace()

    def model_tables(self):
        return build_tables([scan_layout(self.m)])

    def test_revision_is_scoped_by_client_and_code(self):
        frame(self.m, 0, "B01 侧板 1000*550*18=1", date="2024年12月31日")
        frame(self.m, 1200, "b01号 侧板 1100*550*18=1")
        frame(self.m, 2400, "b01号 侧板 1100*550*18=1")
        frame(self.m, 3600, "B01 侧板 900*450*18=1", client="客户乙")
        tables = self.model_tables()
        self.assertEqual(len(tables.full), 4)
        self.assertCountEqual(
            [(r["客户姓名"], r["长(mm)"]) for r in tables.latest], [("客户甲", "1100"), ("客户乙", "900")]
        )
        self.assertEqual([line.action for line in prepare_lines(tables.latest)], ["待核", "待核"])

    def test_same_size_different_process_is_a_conflict(self):
        frame(self.m, 0, "B01 桌面 900*550*18=1 两拼")
        frame(self.m, 1500, "B01 桌面 900*550*18=1 三拼")
        t = self.model_tables()
        self.assertEqual(len(t.latest), 2)
        self.assertTrue(all("冲突" in r["版本状态"] for r in t.latest))
        self.assertTrue(all(r.action == "待核" for r in prepare_lines(t.latest)))

    def test_no_date_is_not_an_old_revision(self):
        frame(self.m, 0, "B01 侧板 1200*550*18=1", date="2025.2.29")
        frame(self.m, 1500, "B01 侧板 1500*550*18=1")
        t = self.model_tables()
        self.assertEqual(len(t.latest), 2)
        self.assertCountEqual([x.action for x in prepare_lines(t.latest)], ["待核", "计入"])

    def test_block_transform_and_material_in_paper_space(self):
        leaf = self.doc.blocks.new("panel")
        frame(leaf, 0, r"HB028 门板\P宽600×厚18×长1200=两件")
        group = self.doc.blocks.new("group")
        group.add_blockref("panel", (100, 20))
        self.m.add_blockref("group", (1000, 2000), dxfattribs={"rotation": 90, "xscale": 2, "yscale": 2})
        self.doc.blocks.new("dop_材料标注")
        paper = self.doc.layouts.new("立面")
        ref = paper.add_blockref("dop_材料标注", (300, 50))
        for key, item in [("NUM1", "WD"), ("NUM2", "05"), ("NUM3", "木饰面")]:
            ref.add_attrib(key, item, (300, 50))
        tables = build_tables([scan_layout(self.m), scan_layout(paper)])
        self.assertEqual(len(tables.latest), 1)
        part = tables.latest[0]
        self.assertEqual(part["图框中心X"], "360")
        self.assertEqual(part["图框中心Y"], "3200")
        self.assertEqual(part["下单日期"], "20250302")
        self.assertEqual(part["客户姓名"], "客户甲")
        self.assertEqual(part["数量"], 2)
        self.assertEqual(part["识别来源"], "块内文字")
        self.assertEqual(part["文字Handle"].count("/"), 2)
        self.assertEqual(tables.blocks[0]["编码/索引"], "WD-05")
        self.assertEqual(tables.blocks[0]["布局"], "立面")

    def test_frame_made_of_lines_and_custom_layers(self):
        points = [(0, 0), (800, 0), (800, 400), (0, 400)]
        for a, b in zip(points, points[1:] + points[:1]):
            self.m.add_line(a, b, dxfattribs={"layer": "木工单"})
        self.m.add_polyline2d(
            [(10, 10), (110, 10), (110, 60), (10, 60)], close=True, dxfattribs={"layer": "零件"}
        )
        text(self.m, "G901 侧板", 80, 320)
        origin = text(self.m, "1200*400*18=2", 80, 300)
        text(self.m, "层板", 60, 40)
        text(self.m, "孤立 800*50*12=1", 2000, 20)
        t = build_tables([scan_layout(self.m, ("木工单",), ("零件",))])
        self.assertEqual(len(t.latest), 1)
        self.assertEqual(t.latest[0]["部件编号"], "G901")
        self.assertEqual(t.latest[0]["文字Handle"], origin.dxf.handle)
        self.assertEqual(len(t.outside), 1)
        self.assertEqual(t.parts[0]["备注/文字"], "层板")
        self.assertEqual(t.parts[0]["长边(mm)"], "100")

    def test_geometry_units_do_not_scale_text_dimensions(self):
        self.m.add_lwpolyline([(0, 0), (2, 0), (2, 1), (0, 1)], close=True, dxfattribs={"layer": "图框"})
        self.m.add_lwpolyline(
            [(0, 0), (0.6, 0), (0.6, 0.2), (0, 0.2)], close=True, dxfattribs={"layer": "部件拆单"}
        )
        self.m.add_mtext("B01 板 600*200*12=1", dxfattribs={"insert": (0.1, 0.1), "char_height": 0.01})
        t = build_tables([scan_layout(self.m, drawing_unit="m")])
        self.assertEqual(t.parts[0]["长边(mm)"], "600")
        self.assertEqual(t.parts[0]["短边(mm)"], "200")
        self.assertEqual(t.latest[0]["长(mm)"], "600")
        self.assertEqual(t.latest[0]["图框宽"], "2000")

    def test_nested_block_attribute_fields_and_free_text(self):
        self.doc.blocks.new("item")
        insert = self.m.add_blockref("item", (0, 0))
        for tag, value in (
            ("CODE", "0005"),
            ("NAME", "背板"),
            ("L", "880"),
            ("W", "540"),
            ("T", "9"),
            ("QTY", "两块"),
        ):
            insert.add_attrib(tag, value, (0, 0))
        other = self.m.add_blockref("item", (400, 0))
        other.add_attrib("规格", "T03 框线 600×25×18=3", (400, 0))
        t = self.model_tables()
        self.assertEqual(len(t.latest), 1)
        self.assertEqual(t.latest[0]["部件编号"], "0005")
        self.assertEqual(t.latest[0]["数量"], 2)
        self.assertEqual(t.outside[0]["部件编号"], "T03")

    def test_grid_with_header_and_missing_cell(self):
        for i, row in enumerate(
            [
                ("编号", "板件名称", "长(mm)", "宽(mm)", "厚(mm)", "件数", "备注"),
                ("A03", "背板", "800", "390", "9", "2", "复尺"),
                ("A04", "底板", "980", "", "18", "1", ""),
            ]
        ):
            for j, v in enumerate(row):
                if v:
                    text(self.m, v, j * 120, 600 - i * 35)
        t = self.model_tables()
        self.assertEqual(len(t.latest), 1)
        self.assertEqual(t.latest[0]["识别来源"], "表格字段")
        self.assertEqual(t.latest[0]["部件编号"], "A03")
        self.assertIn("复尺", t.latest[0]["疑似待复核/提示"])
        self.assertTrue(any("尺寸表" in warning["问题类型"] for warning in t.issues))

    def test_two_aligned_schedules_and_equipment(self):
        for x, y, items in [
            (0, 1000, ("01", "PL-01", "平面图", "A2", "1:50")),
            (850, 1007, ("02", "EL-01", "立面图", "A2", "1:30")),
            (0, 900, ("CT 01", "瓷砖", "厨房", "300*300", "A级")),
            (850, 904, ("WD-02", "橡木板", "12mm", "墙面", "B级")),
        ]:
            for j, item in enumerate(items):
                text(self.m, item, x + j * 100, y)
        text(self.m, "W650*D500*H600-850", 0, 100)
        t = self.model_tables()
        self.assertEqual([s["图号"] for s in t.index], ["PL-01", "EL-01"])
        self.assertEqual(len(t.materials), 2)
        self.assertEqual(t.materials[0]["规格"], "300*300")
        self.assertEqual(len(t.references), 1)
        self.assertEqual(t.latest, [])

    def test_no_frame_no_fake_dimension_or_code(self):
        text(self.m, "侧板 L1000×W400×T18=2", 50, 300)
        text(self.m, "标注 500×600", 50, 100)
        t = self.model_tables()
        self.assertEqual(len(t.latest), 1)
        self.assertEqual(t.latest[0]["部件编号"], "")
        self.assertEqual(prepare_lines(t.latest)[0].action, "待核")

    def test_layout_selection_and_legacy_csv(self):
        frame(self.m, 0, "B012 横板 1200*300*15=2")
        paper = self.doc.layouts.new("打印")
        text(paper, "D01 线条 800×70×12=3", 50, 300)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "尺寸 样图.DXF"
            self.doc.saveas(path)
            t = process_dxf(path, layouts=["model"])
            self.assertEqual(len(t.latest), 1)
            self.assertEqual(len(t.outside), 0)
            self.assertEqual(len(list(Path(tmp).glob("*.csv"))), 5)
            with self.assertRaisesRegex(ValueError, "布局不存在"):
                process_dxf(path, layouts=["没有此布局"])

    def test_equipment_in_shared_mtext_does_not_hide_parts(self):
        frame(self.m, 0, r"嵌入式冰箱 W650*D500*H850\PB03 侧板 1200*400*18=2")
        frame(self.m, 1300, r"D01 收边 800*40*10=1；烤箱 W500*D300*H600")
        t = self.model_tables()
        self.assertCountEqual([s["部件编号"] for s in t.latest], ["B03", "D01"])
        self.assertEqual(len(t.references), 2)
        self.assertTrue(all("侧板" not in row["原始标注"] for row in t.references))

    def test_size_column_is_not_extracted_twice(self):
        for i, row in enumerate(
            [
                ["编号", "板件名称", "规格", "数量", "日期"],
                ["B02", "左侧板", "1000*400*18", "2", "20251201"],
                ["B02", "右侧板", "1000*400*18", "2", "20251201"],
            ]
        ):
            for j, value in enumerate(row):
                text(self.m, value, j * 130, 700 - i * 35)
        t = self.model_tables()
        self.assertEqual(len(t.latest), 2)
        self.assertEqual(len(t.full), 2)
        self.assertEqual([r["数量"] for r in t.latest], [2, 2])
        self.assertTrue(all(line.action == "计入" for line in prepare_lines(t.latest)))

    def test_repeated_attribute_instances_are_not_duplicate_frames(self):
        self.doc.blocks.new("item")
        for x in (0, 1200):
            block = self.m.add_blockref("item", (x, 0))
            for k, v in [
                ("code", "001"),
                ("name", "顶板"),
                ("尺寸", "800*600*20"),
                ("qty", "2"),
                ("日期", "20260101"),
            ]:
                block.add_attrib(k, v, (x, 0))
        t = self.model_tables()
        self.assertEqual(len(t.full), 2)
        self.assertEqual(len(t.latest), 2)
        self.assertEqual({line.action for line in prepare_lines(t.latest)}, {"待核"})

    def test_native_table_roundtrip_and_arbitrary_non_cut_content(self):
        rows = [
            ["柜体板件", "", "", ""],
            ["编号", "名称", "规格", "件数"],
            ["001", "边板", "1200×400×18", "2"],
            ["001", "底板", "100cm*40cm*18mm", "两件"],
        ]
        add_table(self.doc, rows)
        add_table(self.doc, [["编号", "名称", "备注"], ["0003", "五金", "=1+2"]], split=171)
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "内置表.dxf"
            self.doc.saveas(p)
            self.assertEqual(run("all", [str(p)]), 0)
            self.assertEqual(len(list(p.parent.rglob("*_10_原生表_*.csv"))), 2)
            book = load_workbook(next(p.parent.rglob("*.xlsx")))
            self.assertEqual(book.active["D11"].value, 1000)
            self.assertEqual(book.active["M10"].value, "待核")
            ws = book["原生表 01"]
            self.assertIn("柜体板件", ws["A1"].value)
            self.assertIn("明细", ws["A2"].value)
            self.assertEqual(ws["A5"].value, "001")
            self.assertEqual(ws["D5"].value, 2)
            self.assertEqual(ws["D6"].value, "两件")
            self.assertEqual(book["原生表 02"]["C5"].data_type, "s")
            self.assertEqual(book["明细台账（可筛选）"]["AB5"].value, "原生表格")
            book.close()

    def test_native_table_shape_mismatch_does_not_shift_cells(self):
        add_table(self.doc, [["名称", "长", "宽", "厚", "数量"], ["板", "1", "2", "3", "4"]], columns=6)
        text(self.m, "D01 线条 600*80*18=2", 40, 30)
        t = self.model_tables()
        self.assertEqual(len(t.latest), 1)
        self.assertEqual(t.native_tables, [])
        self.assertTrue(any("原生表格" in item["详细说明"] for item in t.issues))
