# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""虚构项目。测试从毫米制需求到可回读的图纸，原生 DWG 作业另在装有 AutoCAD 的机器验证。"""

import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

from drawing.millwork.brief import read
from drawing.millwork.cad import create_dxf
from drawing.millwork.fields import example, field_guide, template
from drawing.millwork.geometry import Rect, outline, split_panels
from drawing.millwork.inspection import Measure, Reading, compare, inspect_pair, read_formulas, read_shapes
from drawing.millwork.plan import plan_house
from drawing.millwork.views import details, overview


class Requirements(unittest.TestCase):
    def test_blank_is_not_a_design(self):
        self.assertFalse(read(template()).ready)
        self.assertEqual(len(field_guide()["sections"]), 6)
        self.assertTrue(all(s["fields"] for s in field_guide()["sections"]))
        with self.assertRaises(ValueError):
            read({"version": "unreleased"})
        with self.assertRaises(ValueError):
            read({"walls": "墙面"})

    def test_units_stable_and_no_silent_guess(self):
        data = example()
        data["walls"][0]["width"] = "4.85米"
        data["walls"][0]["height"] = "２６０ cm"
        data["cabinets"][0]["id"] = "c01"
        brief = read(data)
        self.assertTrue(brief.ready)
        self.assertEqual(brief.digest, read(example()).digest)
        self.assertEqual(read(brief.data).digest, brief.digest)
        for key, value in (
            ("depth", ""),
            ("width", True),
            ("width", -1),
            ("width", 0),
            ("width", 3.00001),
            ("z", "1+2"),
            ("id", "../"),
            ("wall", "NOTFOUND"),
            ("id", "W02"),
            ("hinge", "推拉"),
            ("doors", "两扇"),
            ("unknown", "自动补"),
            ("height", float("nan")),
            ("material", "a\x00b"),
        ):
            with self.subTest(key=key, value=value):
                data = example()
                data["cabinets"][0][key] = value
                with self.assertRaises(ValueError):
                    plan_house(data).brief.require()

    def test_limits_cabinet_and_wall(self):
        for section, key, value in [
            ("walls", "clear_depth", 800),
            ("casings", "x", 0),
            ("casings", "gap", 460),
            ("cabinets", "x", 800),
            ("cabinets", "x", 1900),
            ("cabinets", "depth", 20),
            ("cabinets", "doors", 26),
            ("cabinets", "hinge", "无"),
            ("cladding", "pieces", 0),
            ("cladding", "gap", 1200),
            ("cladding", "cutouts", "报冲突"),
            ("cladding", "z", 500),
        ]:
            with self.subTest(key=key, value=value):
                d = example()
                d[section][0][key] = value
                p = plan_house(d)
                self.assertFalse(p.brief.ready)
                with self.assertRaises(ValueError):
                    p.sample("C01")

    def test_grain_switch_and_single_module(self):
        data = example()
        data.update(cabinets=[], casings=[], obstacles=[])
        data["cladding"] = data["cladding"][-1:]
        data["cladding"][0]["grain"] = "横纹"
        p = plan_house(data)
        self.assertEqual(len(p.pieces), 1)
        self.assertEqual(p.pieces[0].measure.size, (752, 1340, 12))
        s = p.sample("H02")
        self.assertEqual(s.count, 2)
        self.assertEqual(s.pieces[0].measure.quantity, 2)
        self.assertEqual(p.pieces[0].measure.quantity, 4)
        with self.assertRaises(ValueError):
            p.sample("MISSING")

    def test_openings_and_stock(self):
        d = example()
        p = plan_house(d)
        self.assertTrue(p.brief.ready)
        self.assertEqual((p.count, len(p.pieces)), (57, 31))
        self.assertTrue(any(i.field == "G0009" and "原板" in i.message for i in p.brief.issues))
        t = p.sample("T01")
        self.assertEqual([i.measure.quantity for i in t.pieces], [2, 1, 4, 2])
        self.assertEqual([i.measure.length for i in t.pieces], [2114, 904, 2140, 1056])
        d["casings"][0].update(joint="侧夹顶", faces="单面")
        t = plan_house(d).sample("T01")
        self.assertEqual([i.measure.quantity for i in t.pieces], [2, 1, 2, 1])
        self.assertEqual([i.measure.length for i in t.pieces], [2132, 868, 2208, 920])

    def test_three_d_and_sections(self):
        d = example()
        d["cabinets"][0]["hinge"] = "右"
        p = plan_house(d)
        u = p.sample("C01").units[0]
        self.assertEqual(len(u.structure.travel), 4)
        self.assertEqual(u.structure.travel[0].hinge, "right")
        self.assertEqual(len(details(u)), 4)
        for unit in p.units:
            for v in details(unit):
                self.assertTrue(v.marks)
                for m in v.marks:
                    self.assertTrue(Rect(0, 0, v.w, v.h).contains(m.box))
        self.assertTrue(any(m.pen == "VOID" for m in overview(p, d["walls"][0]).marks))

    def test_split_panels_area_and_boundaries(self):
        rng = random.Random(101)
        for _ in range(200):
            a = Rect(0, 0, 1000, 2500)
            b = Rect(
                rng.uniform(-50, 1600), rng.uniform(-40, 3000), rng.randint(1, 1500), rng.randint(1, 3600)
            )
            parts = a.subtract(b)
            cut = a.common(b)
            self.assertAlmostEqual(sum(q.w * q.h for q in parts) + (cut.w * cut.h if cut else 0), a.w * a.h)
            for i, p in enumerate(parts):
                self.assertTrue(a.contains(p))
                self.assertIsNone(p.common(b))
                self.assertFalse(any(p.common(q) for q in parts[i + 1 :]))
        d = example()
        r = d["cladding"][0]
        zones = [(row["id"], outline(row)) for row in d["obstacles"] + d["casings"] + d["cabinets"][:1]]
        panels = split_panels(r, zones, 30)
        self.assertEqual(len(panels), 12)
        self.assertFalse(any(box.common(zone) for box in panels for _, zone in zones))
        with self.assertRaises(ValueError):
            split_panels(r, zones, 4)


def measured(width=800, tag="G0001 层板"):
    return (
        f"U|4\nB|AX-CUT|AA|1|18\nP|0|0\nP|{width}|0\nP|{width}|520\nP|0|520\nT|AX-ID|AB|50|200|{tag}\nEND|2"
    )


class Inspection(unittest.TestCase):
    def test_geometry_is_independent(self):
        left = Reading([Measure("G0001", "层板", 800, 520, 18, 1)])
        self.assertTrue(compare(left, read_shapes(measured(800.01))).matches)
        a = compare(left, read_shapes(measured(805)))
        self.assertFalse(a.matches)
        self.assertEqual(a.differences[0].fields, ("长",))
        self.assertEqual(a.differences[0].right.handles, ("AA",))
        self.assertFalse(compare(left, read_shapes(measured(tag="G0001 背板"))).matches)
        self.assertFalse(compare(left, read_shapes(measured(tag="G0002 层板"))).matches)
        self.assertFalse(compare(Reading(left.parts * 2), left).matches)
        self.assertFalse(compare(Reading(), Reading()).matches)

    def test_invalid_geometry_stays_unverified(self):
        raw = measured()
        for a, b in [
            ("|1|18", "|0|18"),
            ("P|800|0", "P|700|0"),
            ("50|200", "810|200"),
            ("50|200", "0|0"),
            ("P|0|0", "P|0|0\nARC"),
            ("P|0|0", "PLANE\nP|0|0"),
            ("|1|18", "|1|0"),
            ("G0001", "X001"),
        ]:
            self.assertTrue(read_shapes(raw.replace(a, b)).errors)
        for a, b in [
            ("U|4", "U|5"),
            ("END|2", ""),
            ("END|2", "END|3"),
            ("AB", "AA"),
            ("|18", "|nan"),
            ("AX-CUT", "AX-PART"),
        ]:
            with self.assertRaises(ValueError):
                read_shapes(raw.replace(a, b))

    def test_reimport_uses_actual_solids_and_only_formulas(self):
        from export_factory_csv import analyze_dxf

        p = plan_house(example())
        with tempfile.TemporaryDirectory() as td:
            src = create_dxf(p, Path(td) / "复核.dxf")
            d = ezdxf.readfile(src)
            self.assertFalse(d.audit().errors)
            self.assertGreater(len(d.modelspace().query("DIMENSION")), 10)
            self.assertTrue(compare(p.expected(), read_formulas(src)).matches)
            t = analyze_dxf(src)
            self.assertEqual((len(t.latest), len(t.full), len(t.pairs)), (31, 31, 0))
            self.assertEqual(len(t.cabinet.assembly.panels), 32)
            self.assertEqual(len(t.cabinet.travel), 10)
            self.assertEqual(set(t.cabinet.assembly.groups()), {"C01", "C02"})
            with self.assertRaises(FileExistsError):
                create_dxf(p, src)
            dwg = src.with_suffix(".dwg")
            dwg.write_bytes(b"AC1032")
            with patch("drawing.millwork.inspection.observations", return_value=measured()):
                self.assertFalse(inspect_pair(src, dwg).matches)

            def alter(_):
                dwg.write_bytes(b"changed")
                return measured()

            with patch("drawing.millwork.inspection.observations", side_effect=alter):
                with self.assertRaisesRegex(ValueError, "变化"):
                    inspect_pair(src, dwg)
