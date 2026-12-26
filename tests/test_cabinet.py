# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""三维几何、推演、表格、网格和 DXF 集成测试。"""

from __future__ import annotations

import math
import random
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import ezdxf
from ezdxf.acis import api
from ezdxf.render import forms
from openpyxl import load_workbook

from desktop_engine import export_to_stage
from desktop_models import Project
from drawing.cabinet.checks import Options, check_assembly
from drawing.cabinet.dxf import Reader
from drawing.cabinet.exchange import from_payload, from_sheet, read_model, to_payload, write_model
from drawing.cabinet.geometry import candidates, contact_patch, first_swing_clash, opened, separation
from drawing.cabinet.layout import Design, build, outlines
from drawing.cabinet.math3d import ZERO, basis, euler
from drawing.cabinet.mesh import cuboid
from drawing.cabinet.model import FACES, Assembly, Bounds, Panel
from drawing.cabinet.render import Camera, render
from drawing.cabinet.report import export_workbook
from drawing.tabular import Sheet


def rules(model, options=None):
    return [f.rule for f in check_assembly(model, options).findings]


class CabinetGeometry(unittest.TestCase):
    def setUp(self):
        self.side = Panel.from_min("A", "侧板", ZERO, (18, 400, 1800))
        self.shelf = Panel.from_min("B", "层板", (18, 0, 870), (760, 400, 18))

    def test_contact_patch_depth_and_separation(self):
        for value in (0, 5, -4.5):
            shifted = replace(self.shelf, center=(398 + value, 200, 879))
            gap = separation(self.side, shifted)
            self.assertAlmostEqual(gap.distance, value, 6)
            self.assertAlmostEqual(contact_patch(self.side, shifted, gap).area, 7200, 6)
            self.assertEqual(gap.normal, (1, 0, 0))

    def test_corners_and_edges_not_support(self):
        touching = Panel.from_min("C", "层板", (18, 400, 10), (600, 400, 18))
        gap = separation(self.side, touching)
        self.assertEqual(gap.distance, 0)
        self.assertIsNone(contact_patch(self.side, touching, gap))
        report = check_assembly(Assembly([self.side, touching]))
        self.assertFalse(report.joints)
        self.assertIn("疑似悬空", [x.rule for x in report.findings])

    def test_overlapping_bounds_rotated_boards_separate(self):
        a = Panel("a", "层板", ZERO, (1000, 40, 18), (0, 0, 45))
        b = replace(a, code="b", center=(0, 100, 0))
        self.assertEqual(len(list(candidates([a, b], 0))), 1)
        self.assertAlmostEqual(separation(a, b).distance, 100 / math.sqrt(2) - 40)
        self.assertNotIn("板件干涉", rules(Assembly([a, b])))

    def test_slanted_and_gimbal_lock(self):
        for rotation in [(40, 90, -14), (-30, -90, 69), (30, 80, 14), (4, 179, 57)]:
            self.assertLess(
                max(math.dist(a, b) for a, b in zip(basis(rotation), basis(euler(basis(rotation))))), 1e-9
            )
        p = replace(self.shelf, rotation=(11, 0, 0))
        self.assertIn("层板方向异常", rules(Assembly([p])))

    def test_angled_thin_panels_random_roundtrip_and_symmetry(self):
        rng = random.Random(1226)
        for i in range(160):
            panel = Panel(
                str(i),
                "测试板",
                tuple(rng.uniform(-2000, 2000) for _ in range(3)),
                (rng.uniform(80, 2600), rng.uniform(30, 860), rng.uniform(5, 40)),
                tuple(rng.uniform(-180, 180) for _ in range(3)),
            )
            faces = [[panel.corners[n] for n in side] for side in FACES]
            restored = cuboid(faces, "R", "还原")
            self.assertLess(max(min(math.dist(a, b) for a in panel.corners) for b in restored.corners), 1e-4)
            self.assertAlmostEqual(
                separation(panel, self.shelf).distance, separation(self.shelf, panel).distance, 6
            )

    def test_open_nonrectangular_and_duplicate_faces_rejected(self):
        corners = list(self.shelf.corners)
        faces = [[corners[n] for n in side] for side in FACES]
        for unsupported in (faces[:-1], faces + [faces[0]]):
            with self.assertRaises(ValueError):
                cuboid(unsupported, "bad", "错误")
        corners[7] = (760, 387, 899)
        with self.assertRaises(ValueError):
            cuboid([[corners[i] for i in side] for side in FACES], "bad", "变形")

    def test_door_sweep_both_sides(self):
        left = Panel.from_min("D", "左柜门", ZERO, (600, 18, 1800), hinge="left")
        right = replace(left, code="R", hinge="right")
        blocker = Panel.from_min("E", "障碍物", (60, -310, 0), (200, 100, 1000))
        self.assertAlmostEqual(opened(left, 90).center[0], 9)
        self.assertAlmostEqual(opened(right, 90).center[0], 591)
        self.assertGreater(separation(left, blocker).distance, 0)
        self.assertEqual(first_swing_clash(left, [blocker], 0.2)[0], 40)
        self.assertIn("开门干涉", rules(Assembly([left, blocker])))
        self.assertNotIn("开门干涉", rules(Assembly([left, blocker]), Options(swing=False)))

    def test_invalid_input(self):
        for bad in [("1", "2"), (None, 4, 5), (float("inf"), 2, 3), (-10, 5, 5), (0, 2, 3), (True, 3, 3)]:
            with self.assertRaises(ValueError):
                Panel("x", "板", ZERO, bad)
        with self.assertRaises(ValueError):
            Options(tolerance=-1)
        with self.assertRaises(ValueError):
            Bounds((100, 10, 10), (20, 5, 5))
        with self.assertRaisesRegex(ValueError, "重复"):
            Assembly([self.side, self.side]).validate()

    def test_collisions_duplicates_tolerance_and_groups(self):
        duplicate = replace(self.side, code="C")
        self.assertEqual(rules(Assembly([self.side, duplicate])), ["重合板件"])
        independent = replace(self.side, group="柜体 2")
        self.assertNotIn("重合板件", rules(Assembly([self.side, independent])))
        slightly = replace(self.shelf, center=(397.9, 200, 879))
        self.assertNotIn("板件干涉", rules(Assembly([self.side, slightly])))
        self.assertIn("板件干涉", rules(Assembly([self.side, slightly]), Options(tolerance=0)))

    def test_graph_floating_pair_anchor_and_gap(self):
        floating = replace(self.side, code="C", center=(9, 200, 1000))
        model = Assembly([floating, self.shelf], {self.side.group: Bounds(ZERO, (850, 400, 2000))})
        self.assertIn("悬空组件", rules(model))
        model.panels[0] = replace(floating, anchor=True)
        self.assertNotIn("悬空组件", rules(model))
        model.panels[1] = replace(self.shelf, center=(399, 200, 879))
        self.assertIn("疑似悬空", rules(model))
        self.assertNotIn("疑似悬空", rules(model, Options(joint_gap=1.1)))


class CabinetDesign(unittest.TestCase):
    def test_layout_contacts_and_limits(self):
        assembly = build(Design())
        result = check_assembly(assembly)
        self.assertEqual(len(result.joints), 17)
        self.assertFalse(result.findings)
        self.assertTrue(assembly.inferred)
        self.assertIn("门缝偏小", rules(build(Design(gap=0.8))))
        self.assertIn("层板跨度偏大", rules(build(Design(width=1680))))
        self.assertEqual(rules(build(Design(width=1680, dividers=1))), [])
        assembly.panels[0] = replace(assembly.panels[0], center=(4, 285, 1000))
        self.assertIn("超出外廓", rules(assembly))

    def test_parameter_guards_and_single_compartment(self):
        for d in (Design(thickness=0), Design(width=50, dividers=2), Design(depth=15), Design(shelves=31)):
            with self.assertRaises(ValueError):
                build(d)
        self.assertEqual(len(build(Design(back=0, shelves=0, doors=0)).panels), 4)

    def test_inference_explicit_and_implicit_dimension_order(self):
        item = {
            "部件名称": "双开衣柜",
            "部件编号": "K02",
            "长(mm)": "2400",
            "宽(mm)": "1800",
            "厚(mm)": "600",
        }
        options = outlines([item, {**item, "原始行": "W2400 D1800 H600"}, {**item, "部件名称": "冰箱柜设备"}])
        self.assertEqual([x.order for x in options], ["HWD", "WDH"])
        self.assertEqual(options[0].dimensions(), (1800, 600, 2400))
        self.assertEqual(options[0].dimensions("WDH"), (2400, 1800, 600))

    def test_render_depth_buffer_selects_nearer_panel_and_hides_doors(self):
        near = Panel("A", "柜门", (0, 20, 100), (200, 18, 200))
        far = replace(near, code="B", center=(0, 180, 100), name="背板")
        for order in ([near, far], [far, near]):
            camera = Camera(0, 0)
            front = render(order, 240, 240, camera=camera)
            self.assertEqual(front.pick(120, 120).code, "A")
            self.assertIsNone(front.pick(0, 0))
            self.assertEqual(
                render(order, 240, 240, camera=camera, show_doors=False).pick(120, 120).code, "B"
            )


class CabinetExchange(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.assembly = build(Design(width=1960, dividers=1, doors=4))

    def test_json_csv_excel_reimport(self):
        target = self.root / "柜体.xlsx"
        exported = export_workbook(check_assembly(self.assembly), target)
        wb = load_workbook(exported)
        self.assertEqual(wb.active.title, "三维结构概览")
        self.assertEqual(len(wb.active._images), 1)
        wb.close()
        for path in (
            exported,
            write_model(self.assembly, target.with_suffix(".csv")),
            write_model(self.assembly, target.with_suffix(".json")),
        ):
            read = read_model(path)
            self.assertEqual(len(read.panels), 16)
            self.assertTrue(read.inferred)
            self.assertEqual(rules(read), rules(self.assembly))
            self.assertEqual(read.limits, self.assembly.limits)
        self.assertEqual(from_payload(to_payload(self.assembly)), self.assembly)

    def test_explicit_origin_and_invalid_sheet(self):
        headers = ["id", "name", "min_x", "min_y", "min_z", "dx", "dy", "dz", "rz"]
        sheet = Sheet("coords", [headers, ["B", "底板", "10", "0", "0", "60", "40", "18", "90"]])
        model = from_sheet(sheet)
        self.assertEqual(model.panels[0].center, (40, 20, 9))
        self.assertAlmostEqual(model.panels[0].bounds.size[1], 60)
        sheet.formulas.add((1, 4))
        with self.assertRaisesRegex(ValueError, "公式"):
            from_sheet(sheet)
        headers.append("cx")
        with self.assertRaisesRegex(ValueError, "混合"):
            from_sheet(sheet)
        self.assertIsNone(from_sheet(Sheet("2d", [["部件名称", "长", "宽", "厚"]])))

    def test_two_dxf_generations(self):
        for dxf in ("R2010", "R2018"):
            doc = ezdxf.new(dxf, units=4)
            model = doc.modelspace()
            cube = forms.cube().scale(800, 400, 18).rotate_z(math.radians(30)).translate(600, 200, 400)
            for style, layer in (("mesh", "层板A"), ("polyface", "层板B"), ("3dfaces", "层板C")):
                getattr(cube, "render_" + style)(model, dxfattribs={"layer": layer})
            s = model.add_3dsolid(dxfattribs={"layer": "层板D"})
            api.export_dxf(s, [api.body_from_mesh(cube)])
            blk = doc.blocks.new("B")
            blk.add_lwpolyline(
                [(0, 0), (800, 0), (800, 400), (0, 400)], close=True, dxfattribs={"thickness": 18}
            )
            blk2 = doc.blocks.new("板件")
            blk2.add_blockref("B", (0, 0, 18), dxfattribs={"xscale": -1})
            model.add_blockref("板件", (1500, 200, 400), dxfattribs={"rotation": 30, "layer": "层板E"})
            model.add_solid(
                [(0, 0), (800, 0), (0, 400), (800, 400)], dxfattribs={"thickness": 18, "layer": "层板F"}
            )
            path = self.root / f"{dxf}.dxf"
            doc.saveas(path)
            result = read_model(path)
            self.assertEqual(len(result.panels), 6, result.notes)
            mirrored = next(p for p in result.panels if p.name == "层板E")
            self.assertAlmostEqual(mirrored.center[0], 1053.58984, 3)
            self.assertAlmostEqual(mirrored.center[2], 427.0, 3)
            self.assertTrue(all(abs(max(p.size) - 800) < 0.01 for p in result.panels))
            stage = self.root / dxf
            stage.mkdir()
            summary = export_to_stage(path, stage, Project())
            self.assertEqual(summary.counts["spatial"], 6)
            self.assertTrue((stage / "三维检查" / "柜体模型.json").is_file())
            self.assertTrue((stage / summary.workbook).is_file())

    def test_ordinary_2d_geometry_does_not_create_panels(self):
        doc = ezdxf.new("R2010")
        model = doc.modelspace()
        model.add_solid([(0, 0), (2, 0), (0, 3), (2, 3)])
        model.add_lwpolyline([(0, 0), (1, 0), (1, 2), (0, 2)], close=True)
        self.assertEqual(Reader().read(doc.layouts).panels, [])
        model.add_lwpolyline([(0, 0), (2, 0), (2, 4), (0, 4)], close=True, dxfattribs={"thickness": 1.8})
        self.assertEqual(Reader("cm").read(doc.layouts).panels[0].size, (20, 40, 18))

    def test_unclosed_faces_and_skewed_entities_are_skipped(self):
        doc = ezdxf.new("R2018")
        model = doc.modelspace()
        model.add_3dface([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)])
        mesh = forms.cube().scale(200, 80, 10)
        mesh.vertices[2] += ezdxf.math.Vec3((10, 5, 3))
        mesh.render_mesh(model)
        report = Reader().read(doc.layouts)
        self.assertEqual(report.panels, [])
        self.assertTrue(report.notes)
