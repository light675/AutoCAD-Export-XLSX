# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""完全使用合成图纸，验证校订范围、关联、字体控制符和结构。"""

import json
import tempfile
import unittest
from pathlib import Path

import ezdxf
from openpyxl import load_workbook

from drawing.correction.books import load_names, names_book
from drawing.correction.index import file_hash, read_index
from drawing.correction.patches import compile_plan
from drawing.correction.plan import LABEL, LABEL_LAYER, NAME, SPELL, STYLE, create
from drawing.correction.write import store_copy
from drawing.naming.save import write_names
from drawing.naming.source import inspect_table


class LocalCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = self.base / "合成图.dxf"
        self.doc = ezdxf.new("R2018", units=4)
        self.m = self.doc.modelspace()
        self.doc.layers.add("部件拆单")
        self.doc.layers.add("冻结")
        self.doc.layers.get("冻结").lock()

    def prepare(self):
        self.doc.saveas(self.path)
        return create(self.path)

    def shape(self, x, y, w=760, h=410):
        return self.m.add_lwpolyline(
            [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], close=True, dxfattribs={"layer": "部件拆单"}
        )

    def test_selected_text_preserves_units_counts_and_unselected_content(self):
        ent = self.m.add_mtext(
            r"{\f宋体;B03 侧板 710X410*18=2\PB04 背板 790*400*9=1}", dxfattribs={"insert": (25, 26, 0)}
        )
        others = self.m.add_text("层板 900*395*18=3", dxfattribs={"insert": (200, 300)})
        plan = self.prepare()
        raw = self.path.read_bytes()
        self.assertEqual(plan.summary(), {STYLE: 2})
        key = "T-" + ent.dxf.handle
        out = store_copy(plan, {key: "×"}, self.base)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(
            out.read_bytes(),
            raw.replace(ent.text.encode(), ent.text.replace("*", "×").replace("X", "×").encode(), 1),
        )
        after = ezdxf.readfile(out)
        self.assertEqual(after.entitydb[others.dxf.handle].dxf.text, others.dxf.text)
        self.assertFalse(after.audit().errors)
        report = json.loads((out.parent / "核验.json").read_text(encoding="utf8"))
        self.assertEqual(report["source_sha256"], file_hash(self.path))
        self.assertEqual(report["copy_sha256"], file_hash(out))
        self.assertTrue((out.parent / "校订清单.xlsx").is_file())
        out2 = store_copy(plan, {key: "x"}, self.base)
        self.assertNotEqual(out, out2)

    def test_field_locked_ambiguous_dimension_and_equipment_are_ignored(self):
        for description in (
            "开槽 710*410*18=2",
            "1*2*3",
            "W780*D420*H790-820",
            "衣柜 1500*560*2000=1",
            "板件 700*210*18=1-2",
            "板件 800*220*18*2",
            "%<sheet>% 710*410*18=2",
        ):
            self.m.add_text(description)
        self.m.add_text("侧板 800*400*18=1", dxfattribs={"layer": "冻结"})
        self.m.add_text("侧板 800*400*18=1", dxfattribs={"invisible": 1})
        self.doc.layout().add_text("封板 800*400*18=1")
        self.doc.blocks.new("共享").add_text("背板 730*410*9=1")
        self.assertFalse(self.prepare().edits)

    def test_detect_duplicate_handles_without_counting_sort_keys(self):
        first = self.m.add_text("左侧板 750*420*18=1")
        second = self.m.add_text("右侧板 750*420*18=1")
        self.m.set_redraw_order({first.dxf.handle: second.dxf.handle, second.dxf.handle: first.dxf.handle})
        original = self.prepare()
        self.assertEqual(len(original.edits), 2)
        body = self.path.read_bytes()
        newline = original.source.newline
        header = newline.join([b"TEXT", b"  5", second.dxf.handle.encode(), b""])
        self.assertIn(header, body)
        self.path.write_bytes(
            body.replace(header, header.replace(second.dxf.handle.encode(), first.dxf.handle.encode()), 1)
        )
        plan = create(self.path)
        self.assertFalse(plan.edits)
        self.assertEqual(plan.source.skipped["句柄不唯一"], 2)

    def test_labels_only_on_empty_nonduplicate_rectangles(self):
        self.shape(0, 0)
        self.shape(0, 0)
        self.shape(900, 0)
        self.m.add_text("已有", dxfattribs={"insert": (950, 50)})
        self.shape(1800, 0, 360, 900)
        self.doc.layers.add(LABEL_LAYER)
        plan = self.prepare()
        self.assertEqual(plan.summary(), {LABEL: 1})
        row = plan.edits[0]
        out = store_copy(plan, {row.key: "左侧板"}, self.base)
        loaded = ezdxf.readfile(out)
        layer = loaded.layers.get(LABEL_LAYER + "_2")
        self.assertEqual(layer.dxf.plot, 0)
        added = [e for e in loaded.modelspace() if e.dxf.layer == LABEL_LAYER + "_2"]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0].dxf.rotation, 90)
        self.assertEqual(tuple(added[0].dxf.align_point), (1980, 450, 0))
        self.assertFalse(loaded.audit().errors)
        self.assertFalse(create(out).names())

    def test_overlapping_new_labels_blocked(self):
        self.shape(0, 0)
        self.shape(10, 10, 740, 390)
        plan = self.prepare()
        with self.assertRaisesRegex(ValueError, "相交"):
            compile_plan(plan, {e.key: "标签" for e in plan.edits})

    def test_name_workbook_and_control_characters(self):
        self.m.add_mtext("K03 未命名 700*410*18=1")
        self.m.add_text("玄光柜")
        self.shape(400, 250)
        plan = self.prepare()
        path = names_book(plan, self.base / "候选.xlsx")
        original = inspect_table(path)
        self.assertEqual(len(original.missing), 2)
        out = write_names(original, {r.key: "背板" for r in original.missing})
        accepted = load_names(plan, out)
        self.assertEqual(len(accepted), 2)
        accepted.update({e.key: e.proposal for e in plan.edits if e.kind in (STYLE, SPELL)})
        copy = store_copy(plan, accepted, self.base)
        doc = ezdxf.readfile(copy)
        self.assertIn("K03 背板 700×410×18=1", [e.text for e in doc.modelspace().query("MTEXT")])
        self.assertIn("玄关柜", [e.dxf.text for e in doc.modelspace().query("TEXT")])
        key = next(e.key for e in plan.edits if e.kind == NAME)
        for unsafe in ("=x", "x\n0", "%<field>%", r"{\P}", "800*400*18", "B02 侧板"):
            with self.subTest(value=unsafe), self.assertRaises(ValueError):
                compile_plan(plan, {key: unsafe})
        wb = load_workbook(out)
        wb.active["N5"] = "0" * 64
        wb.save(out)
        wb.close()
        with self.assertRaisesRegex(ValueError, "不属于"):
            load_names(plan, out)

    def test_prefix_quantity_unit_and_bare_attribute(self):
        block = self.doc.blocks.new("门板")
        block.add_line((0, 0), (500, 0))
        insert = self.m.add_blockref("门板", (200, 100))
        insert.add_attrib("PART_NAME", "待补名称", insert=(240, 150))
        insert.add_attrib("PHONE", "", insert=(240, 120))
        self.m.add_text("活动层板 1.2m*40cm*18mm=二件")
        plan = self.prepare()
        self.assertEqual(len(plan.names()), 1)
        self.assertEqual(plan.names()[0].target.field_name, "PART_NAME")
        copy = store_copy(plan, {plan.names()[0].key: "门板"}, self.base)
        self.assertEqual(
            ezdxf.readfile(copy).modelspace().query("INSERT").first.get_attrib_text("PART_NAME"), "门板"
        )

    def test_stale_empty_invalid_and_binary(self):
        self.m.add_text("板件 710*430*18=1")
        plan = self.prepare()
        with self.assertRaises(ValueError):
            compile_plan(plan, {})
        with self.assertRaises(ValueError):
            compile_plan(plan, {"bad": "×"})
        self.path.write_bytes(self.path.read_bytes() + b"\r\n")
        with self.assertRaisesRegex(ValueError, "已修改"):
            store_copy(plan, {plan.edits[0].key: "×"}, self.base)
        self.assertEqual(list(self.base.iterdir()), [self.path])
        self.path.write_bytes(b"AutoCAD Binary DXF" + b"\0" * 100)
        with self.assertRaisesRegex(ValueError, "二进制"):
            read_index(self.path)

    def test_unsupported_dxf_version_and_unknown_unit(self):
        ezdxf.new("R2000").saveas(self.path)
        with self.assertRaisesRegex(ValueError, "2007"):
            read_index(self.path)
        self.doc.units = 0
        self.shape(0, 0)
        self.assertFalse(self.prepare().names())


if __name__ == "__main__":
    unittest.main()
