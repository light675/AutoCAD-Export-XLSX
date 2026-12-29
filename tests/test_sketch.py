# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在真实 MCP 客户端中检查草图批处理、可撤回副本与只读审查。"""

import base64
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf
import mcp
from PIL import Image

from drawing import api
from drawing.mcp.server import create_server
from drawing.mcp.workspace import FOLDER, Workspace
from drawing.millwork.cad import create_dxf
from drawing.millwork.fields import example
from drawing.sketch.operations import apply_operations
from drawing.sketch.service import DRAWING

RECT = {"op": "rectangle", "start": [0, 0], "end": [600, 200]}
LINE = {"op": "line", "start": [100, 350], "end": [600, 350], "id": "rail"}


class Sketch(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / FOLDER
        self.file = self.root / "例图.dxf"
        doc = ezdxf.new("R2018", units=4)
        apply_operations(doc, [RECT])
        doc.saveas(self.file)
        self.original = self.file.read_bytes()

    def client(self, **opts):
        return mcp.Client(create_server(Workspace(self.root, **opts)), read_timeout_seconds=60)

    async def call(self, c, name, **kwargs):
        result = await c.call_tool(name, kwargs)
        self.assertFalse(result.is_error, str(result.content)[:300])
        return result.structured_content

    async def test_read_only_and_preview(self):
        for details in (False, True):
            async with self.client(share_details=details) as c:
                tools = {t.name for t in (await c.list_tools()).tools}
                self.assertEqual("review_drawing" in tools, details)
                self.assertNotIn("draw_sketch", tools)
                self.assertNotIn("complete_drawing", tools)
                if details:
                    review = await self.call(c, "review_drawing", source=self.file.name, limit=1)
                    self.assertEqual(review["additions"], 2)
                    self.assertTrue(review["more"])
                    self.assertTrue(
                        (
                            await c.call_tool("review_drawing", {"source": self.file.name, "offset": 1})
                        ).is_error
                    )
                    for source in ("../例图.dxf", "not-a-job", ".hidden.dxf"):
                        self.assertTrue((await c.call_tool("preview_drawing", {"source": source})).is_error)
                    image = await self.call(
                        c, "preview_drawing", source=self.file.name, box=[-20, -20, 610, 250]
                    )
                    self.assertEqual(image["source_sha256"], review["source_sha256"])
                    self.assertGreater(
                        len(Image.open(io.BytesIO(base64.b64decode(image["data"]))).getcolors()), 1
                    )
        self.assertFalse(self.out.exists())

    async def test_complete_recheck_and_undo(self):
        async with self.client(allow_output=True, share_details=True) as c:
            info = await self.call(c, "review_drawing", source=self.file.name)
            args = dict(source=self.file.name, source_sha256=info["source_sha256"])
            job = await self.call(c, "complete_drawing", **args)
            self.assertEqual(job["change_count"], 2)
            self.assertEqual(job["review"]["dimensions"], 2)
            self.assertFalse(job["review"]["additions"])
            file = self.out / job["folder"] / DRAWING
            doc = ezdxf.readfile(file)
            self.assertEqual(
                sorted(e.get_measurement() for e in doc.modelspace().query("DIMENSION")), [200, 600]
            )
            again = dict(source=job["folder"], source_sha256=job["source_sha256"])
            self.assertNotIn("folder", await self.call(c, "complete_drawing", **again))
            copy = await self.call(c, "draw_sketch", **again, operations=[LINE])
            self.assertNotEqual(job["source_sha256"], copy["source_sha256"])
            undo = await self.call(
                c, "previous_drawing", job=copy["folder"], source_sha256=copy["source_sha256"]
            )
            self.assertEqual(undo["source_sha256"], job["source_sha256"])
            self.assertEqual(self.file.read_bytes(), self.original)
            self.file.write_bytes(self.original + b"\n")
            self.assertTrue((await c.call_tool("complete_drawing", args)).is_error)
            self.assertTrue(
                (
                    await c.call_tool(
                        "previous_drawing", dict(job=job["folder"], source_sha256=job["source_sha256"])
                    )
                ).is_error
            )
            self.assertEqual(len(list(self.out.iterdir())), 2)

    async def test_create_and_transform(self):
        ops = [
            RECT,
            LINE,
            {"op": "offset", "target": "$rail", "distance": 100},
            {"op": "trim", "target": "$rail", "start": [110, 350], "end": [400, 350]},
            {"op": "copy", "target": "$rail", "delta": [50, 500], "id": "tmp"},
            {"op": "delete", "target": "$tmp"},
            {"op": "move", "target": "$rail", "delta": [1, 1]},
            {"op": "mirror", "target": "$rail", "axis": "x", "position": 0},
            {"op": "circle", "center": [25, 50], "radius": 10},
            {"op": "arc", "center": [10, 30], "radius": 10, "start_angle": 10, "end_angle": 150},
            {"op": "text", "text": "自定义构件", "at": [200, 100], "height": 10},
            {"op": "polyline", "points": [[200, 200], [100, 400], [10, 200]]},
            {"op": "hatch", "points": [[200, 200], [100, 400], [10, 200]]},
            {"op": "dimension", "start": [0, 0], "end": [600, 0], "base": [0, -50]},
        ]
        async with self.client(allow_output=True, share_details=True) as c:
            job = await self.call(c, "draw_sketch", operations=ops)
            self.assertFalse(job["review"]["errors"])
            self.assertEqual(job["change_count"], len(ops))
            file = self.out / job["folder"] / DRAWING
            doc = ezdxf.readfile(file)
            self.assertEqual(len(doc.modelspace()), 10)
            starts = {tuple(e.dxf.start)[:2] for e in doc.modelspace().query("LINE")}
            self.assertEqual(starts, {(100, 450), (111, 351), (-111, 351)})
            undo = await self.call(
                c, "previous_drawing", job=job["folder"], source_sha256=job["source_sha256"]
            )
            self.assertTrue(undo["empty"])
            self.assertIn("data", await self.call(c, "preview_drawing", source=job["folder"]))

    def test_invalid_or_ambiguous_operations_do_not_publish(self):
        for bad in [
            {"op": "command", "text": "anything"},
            dict(RECT, layer="ax-3D"),
            dict(RECT, start=[True, 0]),
            dict(RECT, start=[1e9, 1]),
            dict(RECT, end=[0, 10]),
            dict(RECT, end=[float("nan"), 2]),
            dict(RECT, filename="x"),
            {"op": "text", "at": [0, 0], "height": 35, "text": "%<field>%"},
            {"op": "polyline", "points": [[0, 0], [40, 40], [0, 30], [40, 0]], "closed": True},
            {"op": "delete", "target": "bogus"},
            {"op": "trim", "target": "$rail", "start": [0, 0], "end": [500, 0]},
            dict(LINE, id="duplicate"),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                api.draw_sketch(None, "", [LINE, bad], self.out)
        self.assertFalse(self.out.exists())

    def test_external_change_aborts_and_preserves_previous(self):
        info = api.review_drawing(self.file)

        def change():
            self.file.write_bytes(self.original + b"\n")
            return self.file

        with self.assertRaisesRegex(ValueError, "变化"):
            api.draw_sketch(self.file, info["source_sha256"], [LINE], self.out, check_source=change)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_same_count_different_position_aborts_publication(self):
        original = ezdxf.document.Drawing.saveas

        def displace(doc, path, *args, **kwargs):
            doc.modelspace().query("LINE")[0].translate(1, 0, 0)
            return original(doc, path, *args, **kwargs)

        with patch.object(ezdxf.document.Drawing, "saveas", displace), self.assertRaisesRegex(ValueError, "回读"):
            api.draw_sketch(None, "", [LINE], self.out)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_review_actual_changes_and_protect_managed_dxf(self):
        doc = ezdxf.readfile(self.file)
        doc.units = 1
        doc.modelspace().add_line((2, 3), (2, 3))
        doc.saveas(self.file)
        self.assertGreaterEqual(api.review_drawing(self.file)["errors"], 2)
        plan = api.plan_house(example())
        output = create_dxf(plan, self.root / "整套.dxf")
        info = api.review_drawing(output)
        self.assertTrue(info["parts"]["matches"])
        self.assertEqual(info["parts"]["measured"], plan.count)
        with self.assertRaisesRegex(ValueError, "木作"):
            api.draw_sketch(output, info["source_sha256"], [LINE], self.out)
        doc = ezdxf.readfile(output)
        doc.modelspace().query("DIMENSION")[0].dxf.text = "120"
        doc.modelspace().query('LWPOLYLINE[layer=="AX-CUT"]')[0].dxf.thickness += 1
        doc.saveas(output)
        info = api.review_drawing(output)
        self.assertGreater(info["errors"], 0)
        self.assertFalse(info["parts"]["matches"])
