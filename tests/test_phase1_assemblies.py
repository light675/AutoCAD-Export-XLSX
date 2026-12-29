# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在独立 CSV、JSON、DXF 上对照 SDK、HTTP 业务路由与 MCP 客户端。"""

from __future__ import annotations

import base64
import tempfile
import unittest
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import mcp

from drawing import api, examples
from drawing.api.worker import execute
from drawing.contracts.codec import decode, encode
from drawing.mcp.server import create_server
from drawing.mcp.workspace import Workspace
from tests.test_api import upload


class AssemblyContracts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def http(self, request, expected=200):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            status, raw = execute("/v1/cabinets/check", encode(request), Path(folder))
        self.assertEqual(status, expected)
        return decode(raw)

    async def test_synthetic_files_match_across_three_entries(self):
        folder = examples.create_examples(self.root, "cabinet")
        async with mcp.Client(create_server(Workspace(folder, share_details=True))) as session:
            for name in (examples.NORMAL, examples.ERRORS, examples.SOLIDS):
                with self.subTest(name=name):
                    source = folder / name
                    before = source.read_bytes()
                    report = api.check_assembly(api.read_model(source))
                    response = self.http({"file": upload(before, name), "include_model": True})
                    result = await session.call_tool("check_cabinet", {"filename": name, "limit": 80})
                    self.assertFalse(result.is_error)
                    page = result.structured_content
                    self.assertEqual(response["panels"], 16)
                    self.assertEqual(response["contacts"], len(report.joints))
                    self.assertEqual(response["pairs"], report.pairs)
                    self.assertEqual(len(response["assembly"]["panels"]), len(report.assembly.panels))
                    self.assertEqual(response["inferred"], report.assembly.inferred)
                    for key in ("panels", "contacts", "inferred"):
                        self.assertEqual(page[key], response[key])
                    self.assertEqual(page["total"], len(report.findings))
                    self.assertEqual(page["issues"], response["findings"][:80])
                    self.assertEqual(page["notes"], response["notes"][:10])
                    self.assertEqual(page["doors"], dict(Counter(t.status for t in report.travel)))
                    self.assertEqual(response["door_travel"], [asdict(t) for t in report.travel])
                    if name == examples.ERRORS:
                        self.assertIn("板件干涉", {f["rule"] for f in response["findings"]})
                    self.assertEqual(source.read_bytes(), before)

    async def test_limited_tool_hides_details_and_rejects_invalid_inputs(self):
        path = self.root / "柜体.json"
        path.write_bytes(encode(api.to_payload(examples.cabinet_example(faulty=True))))
        async with mcp.Client(create_server(Workspace(self.root))) as session:
            result = await session.call_tool("check_cabinet", {"filename": path.name, "limit": 1})
            self.assertFalse(result.is_error)
            page = result.structured_content
            self.assertEqual(page["notes"], [])
            self.assertGreater(page["total"], 1)
            self.assertEqual(len(page["issues"]), 1)
            self.assertEqual(set(page["issues"][0]), {"severity", "rule", "value", "unit"})
            for args in ({"unit": "km"}, {"limit": 81}, {"filename": "../柜体.json"}, {"filename": "柜.dwg"}):
                result = await session.call_tool("check_cabinet", {"filename": path.name, **args})
                self.assertTrue(result.is_error)
                self.assertNotIn(str(self.root), str(result.content))

    def test_design_assembly_options_and_excel_round_trip(self):
        design = api.Design(width=1600, dividers=1, doors=4)
        options = {"swing": False, "tolerance": 0.4}
        response = self.http(
            {"design": asdict(design), "options": options, "include_model": True, "include_excel": True}
        )
        self.assertEqual(response["options"], asdict(api.Options(**options)))
        self.assertEqual([t["status"] for t in response["door_travel"]], ["未启用"] * design.doors)
        same = self.http({"assembly": response["assembly"], "options": options})
        self.assertEqual(same, {k: v for k, v in response.items() if k not in {"file", "assembly"}})
        workbook = self.root / "检查.xlsx"
        workbook.write_bytes(base64.b64decode(response["file"]["data"], validate=True))
        model = api.read_model(workbook)
        self.assertEqual(
            [(p.code, p.size, p.center) for p in model.panels],
            [(p.code, p.size, p.center) for p in api.build(design).panels],
        )

    def test_http_input_and_error_priority(self):
        for request in (
            {},
            {"assembly": {}, "design": {}},
            {"design": {}, "options": {"extra": 1}},
            {"design": {}, "unit": "m"},
            {"file": upload(b"{}", "model.json"), "unit": "cm"},
        ):
            with self.subTest(fields=list(request)):
                self.http(request, 400)
        invalid = {"options": {"tolerance": -1}}
        response = self.http({"file": upload(b"{}", "model.json"), **invalid}, 422)
        self.assertIn("panels", response["error"]["message"])
        response = self.http({"design": {}, **invalid}, 422)
        self.assertIn("穿入公差", response["error"]["message"])
