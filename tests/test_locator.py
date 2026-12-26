# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只用生成的布局检验导出来源、重复图框与预览预算。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

from drawing.locator import index
from drawing.locator.index import decode, encode, locate
from drawing.locator.linework import Linework
from drawing.sample_plan import sample_drawing
from dxf_reader import scan_layout
from export_factory_csv import analyze_dxf, build_tables


def collect(space, unit="mm"):
    drawing = scan_layout(space, drawing_unit=unit)
    tables = build_tables([drawing])
    packet = encode([space], [drawing], tables.full, unit)
    return decode(packet), tables


class LocatorTests(unittest.TestCase):
    def setUp(self):
        self.doc = ezdxf.new("R2010", units=4)
        self.space = self.doc.modelspace()

    def test_opt_in_and_preserve_rows(self):
        with tempfile.TemporaryDirectory() as t:
            target = Path(t) / "测试图.dxf"
            sample_drawing(target)
            plain = analyze_dxf(target)
            traced = analyze_dxf(target, with_locator=True)
        self.assertFalse(plain.locator)
        self.assertEqual(traced.latest, plain.latest)
        sheets = decode(traced.locator)
        self.assertGreater(len(sheets[0].paths), 70)
        for row in traced.latest:
            match = locate(sheets, row)
            self.assertEqual(len(match.indices), 1)
            sheet = sheets[match.sheet]
            mark = sheet.marks[match.indices[0]]
            self.assertEqual(mark.handle, row["文字Handle"])
            self.assertEqual(sheet.marks[sheet.frame_for(match.indices[0])].name, row["图框ID"])
        by_code = locate(sheets, {"对象/编号": "b03"})
        self.assertEqual(len(by_code.indices), 2)
        problem = next(r for r in traced.issues if r["问题类型"] == "同编号尺寸或工艺不一")
        self.assertEqual({sheets[0].marks[i].name for i in locate(sheets, problem).indices}, {"F003", "F004"})

    def test_multiple_layouts_and_fallback(self):
        paper = self.doc.layouts.new("立面")
        for space in (self.space, paper):
            space.add_text("展柜参考", dxfattribs={"height": 10, "insert": (2, 3)})
        sheets = decode(encode([self.space, paper], [scan_layout(self.space), scan_layout(paper)], [], "mm"))
        self.assertEqual(locate(sheets, {"布局": "立面", "原始标注": "柜参考"}).sheet, 1)
        self.assertIn("2 个布局", locate(sheets, {"原始标注": "展柜参考"}).reason)
        self.assertFalse(locate(sheets, {"布局": "找不到", "原始标注": "柜参考"}).indices)
        self.assertFalse(locate(sheets, {}).indices)
        self.assertEqual(locate(sheets, {"X": 2, "Y": 3}).indices, (0,))

    def test_inserts_rotation_and_units(self):
        child = self.doc.blocks.new("T")
        child.add_mtext(
            "P10 层板",
            dxfattribs={"char_height": 0.1, "insert": (1, 0), "attachment_point": 5, "rotation": 30},
        )
        child.add_line((0, 0), (1, 0))
        parent = self.doc.blocks.new("Parent")
        parent.add_blockref("T", (2, 0))
        self.space.add_blockref("Parent", (10, 10), dxfattribs={"rotation": 90})
        sheet = collect(self.space, "m")[0][0]
        mark = sheet.marks[0]
        self.assertAlmostEqual(mark.x, 10000)
        self.assertAlmostEqual(mark.y, 13000)
        self.assertAlmostEqual(mark.height, 100)
        self.assertAlmostEqual(mark.angle, 120)
        self.assertEqual(mark.alignment, 5)
        self.assertEqual(sheet.paths, [[[10000, 12000], [10000, 13000]]])

    def test_linework_arcs_and_limits(self):
        self.space.add_circle((1, 1), 1)
        self.space.add_arc((1, 1), 2, 310, 55)
        self.space.add_lwpolyline([(0, 0, 1), (10, 0, 0)], format="xyb")
        self.space.add_line((20, 0), (22, 0), dxfattribs={"invisible": 1})
        paths = Linework().read(self.space, 1)
        self.assertEqual(len(paths), 3)
        self.assertTrue(all(len(p) > 3 for p in paths))
        self.assertEqual(paths[0][0], paths[0][-1])
        limited = Linework(max_points=22)
        self.assertEqual(limited.read(self.space, 1), [])
        self.assertTrue(limited.incomplete)
        self.assertEqual(Linework(max_nodes=0).read(self.space, 1), [])

    def test_optional_preview_can_drop_only_background(self):
        self.space.add_text("P03 层板")
        self.space.add_circle((10, 0), 22)
        with patch.object(index, "MAX_BYTES", 135):
            sheet = collect(self.space)[0][0]
        self.assertEqual(len(sheet.marks), 1)
        self.assertEqual(sheet.paths, [])
        self.assertTrue(sheet.limited)
        with patch.object(index, "MAX_BYTES", 2):
            self.assertEqual(encode([self.space], [scan_layout(self.space)], [], "mm"), b"")

    def test_material_anchor_survives_grouping(self):
        self.doc.blocks.new("dop_材料标注")
        for i, (layer, name) in enumerate([("A", "白橡"), ("B", "白橡"), ("C", "浅灰")]):
            p = (i * 300, 0)
            group = self.space.add_blockref("dop_材料标注", p, dxfattribs={"layer": layer})
            for k, v in enumerate(["WD", "03", name], 1):
                group.add_attrib(f"NUM{k}", v, p)
        sheets, tables = collect(self.space)
        self.assertEqual(len(tables.blocks), 2)
        for row in tables.blocks:
            hits = locate(sheets, row)
            self.assertEqual(len(hits.indices), row["数量"])
            self.assertTrue(all(sheets[0].marks[i].kind == "图块" for i in hits.indices))
        conflict = next(i for i in tables.issues if i["问题类型"] == "同码不同名")
        self.assertEqual(len(locate(sheets, conflict).indices), 3)

    def test_innermost_frame_and_part_outline(self):
        for w, h, layer in [(2000, 1800, "图框"), (800, 400, "图框"), (200, 100, "板件轮廓")]:
            self.space.add_lwpolyline(
                [(0, 0), (w, 0), (w, h), (0, h)], close=True, dxfattribs={"layer": layer}
            )
        sheet, tables = collect(self.space)
        m = locate(sheet, tables.parts[0])
        self.assertEqual(len(m.indices), 1)
        item = sheet[0].marks[m.indices[0]]
        self.assertEqual(item.kind, "板件")
        self.assertEqual(sheet[0].marks[sheet[0].frame_for(m.indices[0])].name, "F001")
        self.assertEqual(item.bounds, (0, 0, 200, 100))

    def test_duplicate_handles_show_all(self):
        line = self.space.add_text("N11 侧板")
        sheet = collect(self.space)[0][0]
        sheet.marks.append(sheet.marks[0])
        match = locate([sheet], {"文字Handle": line.dxf.handle})
        self.assertEqual(match.indices, (0, 1))
