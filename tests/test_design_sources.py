# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用虚构立面、材料表和真实 MCP SDK 核对资料驱动的局部 DXF 试画。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import ezdxf
import mcp
from openpyxl import Workbook

from drawing import api
from drawing.mcp.server import create_server
from drawing.mcp.workspace import FOLDER, Workspace
from drawing.millwork import sources, workflow
from drawing.millwork.cad import create_dxf
from drawing.millwork.fields import example
from drawing.millwork.inspection import read_dxf_contours

TEXT = "做4扇门，每格3层板，首扇铰链左"
HEADER = "构件编号,材质,板厚(mm),背板厚,原板长,原板宽"
ROW = "C01,暖白哑光,18,9,2800,1220"


def rectangle(doc, layer, x, z, w, h):
    if layer not in doc.layers:
        doc.layers.add(layer)
    return doc.modelspace().add_lwpolyline(
        [(x, z), (x + w, z), (x + w, z + h), (x, z + h)], close=True, dxfattribs={"layer": layer}
    )


def reference_dxf(file):
    doc = ezdxf.new("R2018", units=4)
    rectangle(doc, "墙面 W01", -200, 500, 3200, 2600)
    rectangle(doc, "柜体 C01", -50, 500, 1540, 2350)
    model = doc.modelspace()
    model.add_text("项目名称 玄关试样，需求版次 A01，尺寸依据 方案")
    model.add_mtext("墙面 W01，房间 玄关，墙面位置 右墙，前方净空 2.9米")
    model.add_text("柜体 C01，深 580，竖隔板数 1，门缝 2")
    model.add_text("未编号说明不作为尺寸依据")
    doc.saveas(file)
    return doc


class _Fixture:
    def setUp(self):
        # 预览、几何和协议只读测试也可在限制临时目录 ACL 的 Windows 宿主上运行。
        self.root = Path(tempfile.gettempdir()) / ("design-" + uuid4().hex)
        self.root.mkdir()
        self.addCleanup(self.clean)
        self.prepare()

    def prepare(self):
        self.ref = self.root / "参考.dxf"
        self.bom = self.root / "材料.csv"
        self.doc = reference_dxf(self.ref)
        self.materials(ROW)
        self.args = dict(reference=self.ref.name, materials=self.bom.name, text=TEXT)

    def clean(self):
        for file in self.root.iterdir():
            if file.is_file():
                file.unlink()
        self.root.rmdir()

    def materials(self, *rows):
        self.bom.write_text("\n".join([HEADER, *rows]) + "\n", encoding="utf-8-sig")

    def preview(self, text=TEXT, **options):
        return api.preview_design_sources(self.ref, self.bom, text, **options)

    def client(self, **flags):
        return mcp.Client(create_server(Workspace(self.root, **flags)), read_timeout_seconds=40)

    async def call(self, client, name, **args):
        result = await client.call_tool(name, args)
        self.assertFalse(result.is_error, str(result.content)[:360])
        return result.structured_content

    def stdio(self, *, write=False):
        # 直接调用真实模块的标准输入输出。避免依赖异步 Windows 命名管道。
        command = [
            sys.executable,
            "-B",
            "-m",
            "drawing.mcp",
            "--workspace",
            str(self.root),
            "--share-details",
        ]
        if write:
            command.append("--allow-output")
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            deadline = threading.Timer(45, child.kill)
            deadline.start()

            def rpc(method, n=None, **params):
                body = dict(jsonrpc="2.0", method=method, params=params)
                if n is not None:
                    body["id"] = n
                child.stdin.write((json.dumps(body, ensure_ascii=False) + "\n").encode("utf8"))
                child.stdin.flush()
                while n is not None:
                    response = json.loads(child.stdout.readline())
                    if response.get("id") == n:
                        self.assertNotIn("error", response)
                        return response["result"]

            try:
                rpc(
                    "initialize",
                    1,
                    protocolVersion="2025-11-25",
                    capabilities={},
                    clientInfo={"name": "trial", "version": "1"},
                )
                rpc("notifications/initialized")
                names = {t["name"] for t in rpc("tools/list", 2)["tools"]}
                self.assertIn("preview_design_sources", names)
                self.assertEqual("draw_design_sample" in names, write)
                good = rpc("tools/call", 3, name="preview_design_sources", arguments=self.args)[
                    "structuredContent"
                ]
                self.assertEqual(good["design_id"], self.preview().design_id)
                self.assertTrue(good["check"]["ready_for_sample"])
                conflict = rpc(
                    "tools/call",
                    4,
                    name="preview_design_sources",
                    arguments=dict(self.args, text=TEXT + "，宽1500"),
                )
                self.assertFalse(conflict["structuredContent"]["check"]["ready_for_sample"])
                if write:
                    result = rpc(
                        "tools/call",
                        5,
                        name="draw_design_sample",
                        arguments=dict(self.args, design_id=good["design_id"]),
                    )
                    sample = result["structuredContent"]
                    self.assertEqual(sample["verification"]["measured_pieces"], 4)
                    self.assertTrue((self.root / FOLDER / sample["folder"] / workflow.SAMPLE_DXF).is_file())
            finally:
                child.stdin.close()
                child.wait(timeout=45)
                deadline.cancel()
            self.assertEqual(child.returncode, 0)


class PreviewTests(_Fixture, unittest.TestCase):
    def test_real_stdio_preview(self):
        self.stdio()
        self.assertFalse((self.root / FOLDER).exists())

    def test_real_geometry_units_and_provenance(self):
        self.assertIs(api.preview_design_sources, sources.preview_design_sources)
        self.assertIs(api.draw_design_sample, workflow.draw_design_sample)
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        result = self.preview()
        self.assertTrue(result.plan.brief.ready)
        self.assertEqual(result.design_id, self.preview().design_id)
        self.assertEqual(result.plan.count, 16)
        self.assertEqual(result.ignored_entities, 1)
        self.assertEqual(result.plan.walls["W01"]["clear_depth"], 2900)
        row = result.plan.units[0].row
        self.assertEqual([row[k] for k in ("x", "z", "width", "height", "depth")], [150, 0, 1540, 2350, 580])
        self.assertEqual(
            [row[k] for k in ("thickness", "back", "material", "doors", "hinge")],
            [18, 9, "暖白哑光", 4, "左"],
        )
        facts = {(f.section, f.field): f for f in result.evidence}
        self.assertIn("图元", facts["cabinets", "width"].location)
        self.assertIn("第 2 行 第 3 列", facts["cabinets", "thickness"].location)
        self.assertEqual(facts["cabinets", "shelves"].location, "原话第 1 行")
        self.assertFalse(any(f.field == "id" and f.source == "text" for f in result.evidence))
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, before)

    def test_missing_conflict_uncertainty_and_unparsed_do_not_fall_through(self):
        for text, reason in (
            ("做4扇门，每格3层板", "首扇铰链"),
            (TEXT + "，宽 1500", "1540"),
            (TEXT + "，板厚 20", "第 2 行"),
            (TEXT + "，宽约1540", "不确定"),
            (TEXT + "，另加抽屉", "未识别"),
            (TEXT + "\n柜体 C02，宽约900", "C02"),
        ):
            with self.subTest(text=text):
                result = self.preview(text)
                self.assertFalse(result.plan.brief.ready)
                self.assertIn(reason, str(result.plan.brief.issues))
                with self.assertRaises(ValueError):
                    api.draw_design_sample(self.ref, self.bom, text, result.design_id, self.root / FOLDER)
                self.assertFalse((self.root / FOLDER).exists())
        draft = self.preview(TEXT + "，宽 1500").plan.brief.data
        self.assertNotIn("width", draft["cabinets"][0])

    def test_same_units_and_different_input_digests(self):
        first = self.preview()
        second = self.preview("C01，" + TEXT + "，宽1.54米")
        self.assertTrue(second.plan.brief.ready)
        self.assertEqual(first.plan.brief.digest, second.plan.brief.digest)
        self.assertNotEqual(first.design_id, second.design_id)
        self.materials(ROW.replace(",18,", ",1.8厘米,"))
        third = self.preview()
        self.assertEqual(first.plan.brief.digest, third.plan.brief.digest)
        self.assertNotEqual(first.design_id, third.design_id)
        with self.assertRaisesRegex(ValueError, "重新预览"):
            api.draw_design_sample(self.ref, self.bom, TEXT, first.design_id, self.root / FOLDER)

    def test_model_items_need_quote_units_and_coverage(self):
        raw = "柜体 C01，做4扇门，每格3层板，首扇铰链左"
        items = [
            dict(section="cabinets", row=1, field=k, value=v, line=1)
            for k, v in [("doors", "4"), ("shelves", "3"), ("hinge", "左")]
        ]
        checked = self.preview(raw, items=items)
        self.assertTrue(checked.plan.brief.ready, checked.plan.brief.issues)
        self.assertEqual(checked.plan.brief.digest, self.preview().plan.brief.digest)
        contextual = self.preview(items=items)
        self.assertTrue(contextual.plan.brief.ready, contextual.plan.brief.issues)
        self.assertFalse(any(f.field == "id" and f.source == "text" for f in contextual.evidence))
        for changed in (items[1:], [*items, dict(items[0], field="width", value="1540")], []):
            self.assertFalse(self.preview(raw, items=changed).plan.brief.ready)
        for omitted in ("，材质 黑色", "，另外做抽屉", "，取消门板", "，柜体 C02，深 560"):
            with self.subTest(omitted=omitted):
                result = self.preview(raw + omitted, items=items)
                self.assertFalse(result.plan.brief.ready)
        changed = self.preview(raw + "，材质 黑色", items=items)
        self.assertIn("黑色", str(changed.plan.brief.issues))
        self.assertNotIn("material", changed.plan.brief.data["cabinets"][0])

    def test_follow_reference_does_not_silence_extra_requests(self):
        self.assertTrue(self.preview("请按图" + TEXT).plan.brief.ready)
        self.assertFalse(self.preview("按图试画").plan.brief.ready)
        self.doc.modelspace().add_text("柜体 C01，" + TEXT)
        self.doc.saveas(self.ref)
        self.assertTrue(self.preview("请按参考图和材料清单试画。").plan.brief.ready)
        self.assertFalse(self.preview("请按参考图试画，另外做抽屉").plan.brief.ready)

    def test_brief_spoken_counts_and_negative_qualifiers(self):
        for raw in (
            "照着这张参考图做吧，材料按清单，四扇门，每格放三块层板，第一扇合页在左侧",
            "按图做\n四扇门，每格三层板，首扇铰链左",
        ):
            result = self.preview(raw)
            self.assertTrue(result.plan.brief.ready)
            self.assertEqual(result.plan.brief.digest, self.preview().plan.brief.digest)
            self.assertFalse(self.preview(raw + "，另外加抽屉").plan.brief.ready)
            self.assertFalse(self.preview(raw + "，宽约 1100").plan.brief.ready)

    def test_no_implicit_unit_conversion_for_geometry(self):
        for unit in (0, 1, 6):
            self.doc.units = unit
            self.doc.saveas(self.ref)
            with self.assertRaisesRegex(ValueError, "毫米"):
                self.preview()

    def test_ambiguous_geometry_and_wrong_wall_are_blocked(self):
        for problem in ("duplicate", "outside", "arc", "tilted", "hidden", "wall", "submillimetre"):
            with self.subTest(problem=problem):
                doc = reference_dxf(self.ref)
                frame = list(doc.modelspace().query("LWPOLYLINE"))[1]
                if problem == "duplicate":
                    rectangle(doc, "柜体 C01", 10, 550, 950, 580)
                if problem == "outside":
                    frame.translate(2200, 0, 0)
                if problem == "arc":
                    frame[0] = (-50, 500, 0, 0, 1)
                if problem == "tilted":
                    frame[0] = (-49, 500)
                if problem == "hidden":
                    doc.layers.get("柜体 C01").off()
                if problem == "wall":
                    rectangle(doc, "墙面 W02", -200, 500, 3200, 2600)
                if problem == "submillimetre":
                    frame.translate(0.0002, 0, 0)
                doc.saveas(self.ref)
                result = self.preview()
                self.assertFalse(result.plan.brief.ready)
                self.assertTrue(any(i.field.startswith("reference.") for i in result.plan.brief.issues))

    def test_frames_identified_by_visible_numbered_labels(self):
        model = self.doc.modelspace()
        for frame, layer, label, point in zip(
            list(model.query("LWPOLYLINE")),
            ("墙体", "柜体"),
            ("墙面 W01", "柜体 C01"),
            ((2000, 1600), (1000, 1200)),
            strict=True,
        ):
            self.doc.layers.add(layer)
            frame.dxf.layer = layer
            model.add_text(label, dxfattribs={"insert": point})
        self.doc.saveas(self.ref)
        result = self.preview()
        self.assertTrue(result.plan.brief.ready, result.plan.brief.issues)
        self.assertEqual(result.plan.units[0].row["x"], 150)
        model.add_text("柜体 C02", dxfattribs={"insert": (1000, 1500)})
        self.doc.saveas(self.ref)
        ambiguous = self.preview()
        self.assertFalse(ambiguous.plan.brief.ready)
        self.assertIn("多个编号", str(ambiguous.plan.brief.issues))

    def test_mixed_materials_do_not_cross_codes_or_use_order(self):
        second = self.doc.modelspace().add_text(
            "护墙板 H01，墙号 W01，左距 1850，底高 200，宽 1000，高 1800，分格数 3，分缝 4，遇障碍 报冲突，纹理 竖纹"
        )
        self.doc.saveas(self.ref)
        self.materials("H01,橡木,12,,2800,1220", ROW)
        result = self.preview("柜体 C01，" + TEXT)
        self.assertTrue(result.plan.brief.ready, result.plan.brief.issues)
        self.assertEqual(result.plan.brief.data["cladding"][0]["material"], "橡木")
        self.assertTrue(any(f.location == "图元 " + second.dxf.handle for f in result.evidence))
        self.assertFalse(self.preview().plan.brief.ready)
        with self.assertRaisesRegex(ValueError, "多个"):
            api.draw_design_sample(
                self.ref, self.bom, "柜体 C01，" + TEXT, result.design_id, self.root / FOLDER
            )
        self.assertFalse((self.root / FOLDER).exists())

    def test_bad_or_ambiguous_materials_block(self):
        for rows in (
            (),
            (ROW.replace("C01", "C02"),),
            (ROW, ROW.replace("18", "16")),
            (ROW, ROW.replace("2800", "2600")),
            (ROW.replace("18", "=9*2"),),
            (ROW.replace("暖白哑光", "待确认"),),
            (ROW.replace("18", "abc"),),
        ):
            with self.subTest(rows=rows):
                self.materials(*rows)
                self.assertFalse(self.preview().plan.brief.ready)
        self.bom.write_text("编号,名称,长,宽,厚,数量\nC01,侧板,100,40,9,1\n", encoding="utf8")
        self.assertFalse(self.preview().plan.brief.ready)

    def test_xlsx_values_and_prohibited_formula(self):
        self.bom = self.root / "清单.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.append(HEADER.split(","))
        sheet.append(["C01", "暖白哑光", 18, 9, 2800, 1220])
        other = book.create_sheet("历史")
        other.append(HEADER.split(","))
        other.append(["C01", "灰色", 18, 9, 2800, 1220])
        other.sheet_state = "hidden"
        book.save(self.bom)
        self.assertTrue(self.preview().plan.brief.ready)
        sheet["C2"] = "=9*2"
        book.save(self.bom)
        book.close()
        self.assertFalse(self.preview().plan.brief.ready)


class ReviewTests(_Fixture, unittest.TestCase):
    def test_views_and_measured_parts_cover_supported_types(self):
        plan = api.plan_house(example())
        for unit in plan.units:
            with self.subTest(owner=unit.key):
                scope = plan.sample(unit.key)
                path = create_dxf(scope, self.root / (unit.key + ".dxf"), sample=True)
                review = api.review_sample_dxf(scope, path)
                self.assertEqual(review["measured_pieces"], scope.count)
                self.assertEqual(review["cabinet_solids"], scope.count if unit.structure else 0)
                self.assertGreaterEqual(review["dimensions"], 2)
                self.assertFalse(review["dwg_checked"])

    def test_real_dxf_modifications_are_detected(self):
        scope = self.preview().plan.sample("C01")
        file = create_dxf(scope, self.root / "试样.dxf", sample=True)
        for layer in ("AX-ID", "AX-PART", "AX-CUT", "AX-3D", "AX-DIM", "AX-WALL", "AX-BODY"):
            with self.subTest(layer=layer):
                doc = ezdxf.readfile(file)
                obj = next(e for e in doc.modelspace() if e.dxf.layer == layer)
                if layer == "AX-CUT":
                    obj.dxf.thickness += 1
                elif layer == "AX-DIM":
                    obj.dxf.text = "880"
                elif layer == "AX-BODY":
                    obj.translate(1, 0, 0)
                else:
                    doc.modelspace().delete_entity(obj)
                modified = self.root / (layer + ".dxf")
                doc.saveas(modified)
                with self.assertRaises(ValueError):
                    api.review_sample_dxf(scope, modified)


class Permissions(_Fixture, unittest.IsolatedAsyncioTestCase):
    async def test_detail_and_write_flags_are_independent(self):
        for details in (False, True):
            for write in (False, True):
                async with self.client(share_details=details, allow_output=write) as c:
                    tools = {t.name: t for t in (await c.list_tools()).tools}
                    self.assertEqual("preview_design_sources" in tools, details)
                    self.assertEqual("draw_design_sample" in tools, details and write)
                    self.assertNotIn("approve_and_draw", tools)
                    if details:
                        self.assertTrue(tools["preview_design_sources"].annotations.read_only_hint)
                    if write and details:
                        self.assertFalse(tools["draw_design_sample"].annotations.read_only_hint)
        self.assertFalse((self.root / FOLDER).exists())

    async def test_preview_evidence_paging_blockers_and_no_side_effects(self):
        async with self.client(allow_output=True, share_details=True) as c:
            first = await self.call(c, "preview_design_sources", **self.args, limit=2)
            self.assertTrue(first["check"]["ready_for_sample"])
            self.assertEqual(first["design_id"], self.preview().design_id)
            self.assertTrue(first["more"])
            self.assertNotIn(str(self.root), str(first))
            for bad in (
                {"reference": "../参考.dxf"},
                {"materials": "参考.dxf"},
                {"limit": 0},
                {"offset": 2},
                {"issue_offset": 1},
            ):
                self.assertTrue((await c.call_tool("preview_design_sources", {**self.args, **bad})).is_error)
            second = await self.call(
                c, "preview_design_sources", **self.args, design_id=first["design_id"], offset=2
            )
            self.assertEqual(len(second["evidence"]) + 2, first["evidence_count"])
            self.assertFalse(second["more"])
            conflict = dict(self.args, text=TEXT + "，宽 1400")
            result = await self.call(c, "preview_design_sources", **conflict)
            self.assertFalse(result["check"]["ready_for_sample"])
            self.assertIn("1400", str(result["check"]["next_questions"]))
            self.assertTrue(
                (
                    await c.call_tool("draw_design_sample", dict(conflict, design_id=result["design_id"]))
                ).is_error
            )
            self.materials(ROW.replace("暖白哑光", "灰色"))
            stale = dict(self.args, design_id=first["design_id"])
            for name in ("preview_design_sources", "draw_design_sample"):
                self.assertTrue((await c.call_tool(name, stale)).is_error)
        self.assertFalse((self.root / FOLDER).exists())


class DrawTests(_Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.prepare()

    def test_real_stdio_sample(self):
        self.stdio(write=True)

    async def test_mcp_writes_reviewed_sample_without_dwg_or_code(self):
        originals = {p.name: p.read_bytes() for p in (self.ref, self.bom)}
        async with self.client(allow_output=True, share_details=True) as c:
            info = await self.call(c, "preview_design_sources", **self.args)
            args = dict(self.args, design_id=info["design_id"])
            with patch.object(workflow.native, "ready", side_effect=AssertionError("不能启动 DWG")):
                result = await self.call(c, "draw_design_sample", **args)
                another = await self.call(c, "draw_design_sample", **args)
            self.assertNotEqual(result["folder"], another["folder"])
            self.assertEqual(result["phase"], "待确认")
            self.assertEqual(result["owner"], "C01")
            self.assertEqual(result["brief_id"], info["check"]["brief_id"])
            self.assertNotIn("user_code", str(result))
            self.assertNotIn(str(self.root), str(result))
            self.assertEqual(result["count"], 4)
            self.assertTrue(result["verification"]["matches"])
            self.assertFalse(result["verification"]["dwg_checked"])
            self.assertEqual(result["verification"]["measured_pieces"], result["count"])
            folder = self.root / FOLDER / result["folder"]
            self.assertTrue((folder / workflow.SAMPLE_PDF).is_file())
            self.assertFalse((folder / workflow.SAMPLE_DWG).exists())
            content = json.loads((folder / workflow.RECEIPT).read_text("utf8"))
            self.assertEqual(content["inputs"], info["inputs"])
            self.assertEqual(content["dxf_review"]["sha256"], content["files"][workflow.SAMPLE_DXF])
            self.assertNotIn(str(self.root), str(content))
            self.assertEqual(len(read_dxf_contours(ezdxf.readfile(folder / workflow.SAMPLE_DXF)).contours), 4)
            self.assertEqual({p.name: p.read_bytes() for p in (self.ref, self.bom)}, originals)

    async def test_receipt_preserves_manual_gate_and_rechecks_inputs(self):
        from drawing.millwork.sources import check_inputs

        workspace = Workspace(self.root, allow_output=True, share_details=True)
        result = self.preview()
        with patch.object(workflow.secrets, "randbelow", return_value=1234567):
            job = api.draw_design_sample(
                self.ref, self.bom, TEXT, result.design_id, workspace.outputs(create=True)
            )
        args = dict(reviewer="测试员", confirmed=True, code="01234567", resolve_input=workspace.source)
        data = result.plan.brief.data
        with patch.object(workflow.native, "ready", return_value=False) as native:
            for bad in ({"confirmed": False}, {"code": "00000000"}, {"resolve_input": None}):
                with self.assertRaises(ValueError):
                    api.deliver(data, workspace.outputs(), job.folder, **{**args, **bad})
            native.assert_not_called()
            with self.assertRaisesRegex(ValueError, "AutoCAD"):
                api.deliver(data, workspace.outputs(), job.folder, **args)
            self.materials(ROW.replace("18", "16"))
            with self.assertRaisesRegex(ValueError, "材料清单"):
                api.deliver(data, workspace.outputs(), job.folder, **args)
            native.assert_called_once()
            with self.assertRaises(ValueError):
                check_inputs({"reference": {"name": "../x.dxf"}, "materials": {}}, workspace.source)

    async def test_change_during_work_or_bad_output_leaves_no_published_sample(self):
        output = self.root / FOLDER
        result = self.preview()
        for changed in (self.ref, self.bom, None):
            with self.subTest(changed=changed):
                before = changed.read_bytes() if changed else None

                def modify(scope, path, *, code, target=changed):
                    path.write_bytes(b"synthetic proof")
                    if target:
                        target.write_bytes(b"changed")
                    else:
                        file = path.parent / workflow.SAMPLE_DXF
                        doc = ezdxf.readfile(file)
                        next(e for e in doc.modelspace() if e.dxf.layer == "AX-DIM").dxf.text = "wrong"
                        doc.saveas(file)

                with patch.object(workflow, "proof", side_effect=modify), self.assertRaises(ValueError):
                    api.draw_design_sample(self.ref, self.bom, TEXT, result.design_id, output)
                if changed:
                    changed.write_bytes(before)
                self.assertEqual(list(output.iterdir()), [])
