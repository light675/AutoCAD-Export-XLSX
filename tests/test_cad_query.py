# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""验证 CAD 局部查询的图块变换、属性、几何、分页及版本检查。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

from drawing.api import CadReader
from drawing.examples import SOLIDS, create_examples


def drawing(path: Path):
    doc = ezdxf.new("R2013", setup=True, units=4)
    m = doc.modelspace()
    doc.layers.new("木作")
    leaf = doc.blocks.new("柜体")
    leaf.add_text("L-01 层板", dxfattribs={"insert": (10, 20, 30)})
    leaf.add_line((1, 0), (4, 0))
    group = doc.blocks.new("全屋")
    group.add_blockref("柜体", (5, 0))
    ref = m.add_blockref(
        "全屋", (600, 700), dxfattribs={"layer": "木作", "rotation": 90, "xscale": 2, "yscale": 2}
    )
    ref.add_attrib("用途", "玄关", (602, 708))
    m.add_mtext("A" * 680 + "灯带\\P说明", dxfattribs={"insert": (7, 8, 9)})
    m.add_line((10, 20), (13, 24))
    m.add_circle((7, 8), 12)
    m.add_arc((6, 7), 5, 0, 90)
    m.add_lwpolyline([(10, 20), (20, 20), (20, 35), (10, 35)], close=True, dxfattribs={"thickness": 18})
    m.add_polyline2d([(v, v + 2) for v in range(56)])
    m.add_linear_dim(base=(0, 150), p1=(0, 0), p2=(1200, 0), text="1210（覆盖文字）").render()
    m.add_text("隐藏", dxfattribs={"invisible": 1})
    doc.layout().add_point((15, 11))
    doc.saveas(path)


class Queries(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.path = self.root / "图纸.dxf"
        drawing(self.path)
        self.reader = CadReader()

    def query(self, *kinds, **options):
        return self.reader.query(self.path, kinds=list(kinds), **options)

    def test_transformed_blocks_attributes_and_hidden_entities(self):
        page = self.query("TEXT", layer="木作", contains="l-01", layout="model")
        self.assertEqual(page["total"], 1)
        text = page["rows"][0]
        self.assertEqual(text["xyz"], [560, 730, 30])
        self.assertEqual(text["handle"].count("/"), 2)
        self.assertEqual(self.query(handles=[text["handle"]])["rows"], [text])
        self.assertEqual(self.query("TEXT", box=[558, 710, 580, 732])["rows"], [text])
        self.assertFalse(self.query("TEXT", box=[558, 710, 580, 728])["rows"])
        self.assertEqual(self.query("LINE", layer="木作")["rows"][0]["length"], 6)
        attr = self.query("ATTRIB", contains="玄关")["rows"][0]
        self.assertEqual((attr["tag"], attr["xyz"]), ("用途", [602, 708, 0]))
        self.assertEqual(self.query("INSERT", contains="全屋")["total"], 1)
        self.assertEqual(self.query("TEXT", expand_blocks=False)["total"], 0)
        self.assertEqual(self.query("TEXT")["skipped"]["隐藏对象"], 1)
        self.assertFalse(self.query("POINT", layout="Model")["rows"])
        self.assertEqual(self.query("POINT")["rows"][0]["xyz"], [15, 11, 0])

    def test_curves_extrusions_and_dimension_text_are_distinct(self):
        line = self.query("LINE", layer="0")["rows"][0]
        self.assertEqual((line["xyz"], line["end"], line["length"]), ([10, 20, 0], [13, 24, 0], 5))
        circle = self.query("circle")["rows"][0]
        self.assertEqual(circle["world_radius"], 12)
        self.assertEqual(self.query("ARC")["rows"][0]["end"], [6, 12, 0])
        shape = self.query("LWPOLYLINE")["rows"][0]
        self.assertTrue(shape["closed"])
        self.assertEqual(len(shape["vertices"]), 4)
        self.assertEqual(shape["extrusion_delta"], [0, 0, 18])
        path = self.query("POLYLINE")["rows"][0]
        self.assertEqual(path["vertex_count"], 56)
        self.assertEqual(len(path["vertices"]), 32)
        self.assertTrue(path["truncated_vertices"])
        dim = self.query("DIMENSION")["rows"][0]
        self.assertIn("1210", dim["text"])
        self.assertEqual(dim["world_measurement"], 1200)
        self.assertEqual(dim["witness"], [[0, 0, 0], [1200, 0, 0]])
        long = self.query("MTEXT", contains="灯带")["rows"][0]
        self.assertTrue(long["truncated_text"])
        self.assertIn("灯带\n说明", long["text"])

    def test_acis_from_training_assembly(self):
        folder = create_examples(self.root, "cabinet")
        result = self.reader.query(folder / SOLIDS, kinds=["3DSOLID"], limit=32)
        self.assertEqual(result["total"], 16)
        self.assertTrue(all(min(r["size"]) > 0 and len(r["rotation_deg"]) == 3 for r in result["rows"]))

    def test_repeated_and_recursive_blocks_are_limited(self):
        doc = ezdxf.new()
        b = doc.blocks.new("轮廓")
        b.add_circle((0, 0), 10)
        b.add_blockref("轮廓", (0, 0))
        doc.modelspace().add_blockref(
            "轮廓", (10, 20), dxfattribs={"column_count": 2, "column_spacing": 50, "xscale": 2, "yscale": 1}
        )
        doc.saveas(self.path)
        rows = self.query("CIRCLE")
        self.assertEqual(rows["total"], 2)
        self.assertEqual(rows["rows"][1]["xyz"], [60, 20, 0])
        self.assertNotIn("world_radius", rows["rows"][0])
        self.assertIn("循环或过深图块", rows["skipped"])
        with patch("drawing.cad_query.MAX_BLOCK_ENTITIES", 1):
            self.assertIn("块展开达到上限", self.query()["skipped"])

    def test_targeted_queries_do_not_consume_the_budget_on_unrelated_blocks(self):
        doc = ezdxf.new()
        block = doc.blocks.new("细节")
        for i in range(24):
            block.add_line((i, 0), (i, 10))
        block.add_text("背板厚度")
        first = doc.modelspace().add_blockref("细节", (0, 0))
        last = doc.modelspace().add_blockref("细节", (100, 0))
        doc.saveas(self.path)
        code = self.query("TEXT")["rows"][-1]["handle"]
        self.assertTrue(code.startswith(last.dxf.handle))
        with patch("drawing.cad_query.MAX_BLOCK_ENTITIES", 4):
            self.assertTrue(self.query()["limited"])
            self.assertEqual(self.query("TEXT")["total"], 2)
            self.assertFalse(self.query("TEXT")["limited"])
            self.assertEqual(self.query(contains="背板")["total"], 2)
            self.assertEqual(self.query("TEXT", handles=[code])["rows"][0]["xyz"][0], 100)
            self.assertFalse(self.query(handles=[first.dxf.handle], expand_blocks=False)["limited"])

    def test_validation_and_cache_invalidation(self):
        for bad in (
            dict(limit=33),
            dict(limit=True),
            dict(offset=1),
            dict(box=[0, 0, float("nan"), 2]),
            dict(box=[1, 2, 0, 4]),
            dict(box=[0]),
            dict(handles="2A"),
            dict(contains="x" * 256),
        ):
            with self.assertRaises(ValueError):
                self.query(**bad)
        with self.assertRaises(ValueError):
            self.query("INVALID")
        p1 = self.query(limit=1)
        sha = p1["source_sha256"]
        self.assertTrue(p1["more"])
        with patch("drawing.cad_query.read_dxf_safely", side_effect=AssertionError):
            p2 = self.query(offset=1, limit=1, source_sha256=sha)
            self.assertNotEqual(p1["rows"], p2["rows"])
        self.path.write_bytes(self.path.read_bytes() + b" \n")
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.query(offset=1, source_sha256=sha)
        self.assertNotEqual(self.query()["source_sha256"], sha)
