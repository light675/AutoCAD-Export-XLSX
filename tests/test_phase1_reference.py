# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""参考明细只产生候选，原件与参考版本必须在批准另存时仍然有效。"""

from __future__ import annotations

import base64
import hashlib
import tempfile
import unittest
from pathlib import Path

import ezdxf
import mcp

from drawing import api
from drawing.api.worker import execute
from drawing.contracts.codec import decode, encode
from drawing.correction.index import file_hash
from drawing.mcp.server import create_server
from drawing.mcp.workspace import FOLDER, Workspace
from drawing.naming.source import checksum
from tests.test_api import CSV, upload

REFERENCE = "编号,名称,长,宽,厚,件数\nA01,左侧板,1200,410,18,1\nA02,,600,300,18,1\n".encode("utf-8-sig")


class ReferenceContracts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "下料.csv"
        self.source.write_bytes(CSV)
        self.ref = self.root / "参考.csv"
        self.ref.write_bytes(REFERENCE)
        self.output = self.root / "校订"

    def plan(self):
        path = self.root / "板件.dxf"
        doc = ezdxf.new("R2018", units=4)
        doc.modelspace().add_text("层板 710*410*18=2")
        doc.saveas(path)
        plan = api.plan_corrections(path, self.ref)
        self.assertEqual(plan.evidence["reference"], 1)
        self.assertEqual(plan.reference_digest, hashlib.sha256(REFERENCE).hexdigest())
        return plan, {plan.edits[0].key: "×"}

    def test_reference_digest_and_candidates_are_read_only(self):
        target = self.root / "未批准.csv"
        plan = api.plan_names(self.source, self.ref)
        self.assertEqual(plan.reference_count, 1)
        self.assertEqual(plan.source.reference_digest, file_hash(self.ref))
        self.assertEqual(checksum(self.ref), hashlib.sha256(REFERENCE).hexdigest())
        item = plan.source.missing[0]
        self.assertEqual(plan.suggestions[item.key].name, "左侧板")
        self.assertEqual(self.source.read_bytes(), CSV)
        self.assertEqual(set(self.root.iterdir()), {self.source, self.ref})
        with self.assertRaisesRegex(ValueError, "无需再次"):
            api.plan_names(self.source, self.source)
        with self.assertRaisesRegex(ValueError, "至少确认"):
            api.write_names(plan.source, {}, target)
        self.ref.write_bytes(REFERENCE + b"\n")
        with self.assertRaisesRegex(ValueError, "参考资料已变化"):
            api.write_names(plan.source, {item.key: "左侧板"}, target)
        self.assertFalse(target.exists())
        self.assertEqual(self.source.read_bytes(), CSV)

    async def test_preview_and_approved_copy_match_between_http_and_mcp(self):
        def http(route, data, expected=200):
            with tempfile.TemporaryDirectory(dir=self.root) as tmp:
                status, payload = execute("/v1/names/" + route, encode(data), Path(tmp))
            self.assertEqual(status, expected)
            return decode(payload)

        request = {"file": upload(CSV, self.source.name)}
        preview = http("preview", {**request, "reference": upload(REFERENCE, self.ref.name)})
        workspace = Workspace(self.root, allow_output=True, share_details=True)
        async with mcp.Client(create_server(workspace)) as client:
            response = await client.call_tool(
                "preview_names", {"filename": self.source.name, "reference": self.ref.name}
            )
            self.assertFalse(response.is_error)
            page = response.structured_content
            for key in ("document_id", "reference_id", "records"):
                self.assertEqual(preview[key], page[key])
            self.assertEqual(preview["rows"][0]["suggestion"], page["rows"][0]["suggestion"])
            approved = {page["rows"][0]["id"]: "左侧板"}
            edits = {"document_id": preview["document_id"], "changes": approved}
            bad = {**edits, "document_id": "0" * 64}
            error = http("apply", {**request, **bad}, 400)
            self.assertIn("文件与预览不一致", error["error"]["message"])
            for changes, confirmed in ((bad, True), (edits, False)):
                failure = await client.call_tool(
                    "apply_names", {"filename": self.source.name, "confirmed": confirmed, **changes}
                )
                self.assertTrue(failure.is_error)
                self.assertFalse((self.root / FOLDER).exists())
            after = http("apply", {**request, **edits})
            success = await client.call_tool(
                "apply_names", {"filename": self.source.name, "confirmed": True, **edits}
            )
            self.assertFalse(success.is_error)
            info = success.structured_content
            output = self.root / FOLDER / info["folder"] / info["file"]
            self.assertEqual(output.read_bytes(), base64.b64decode(after["file"]["data"], validate=True))
            self.assertEqual(api.plan_names(output).source.missing, [])
        self.assertEqual(self.source.read_bytes(), CSV)
        self.assertEqual(self.ref.read_bytes(), REFERENCE)

    def test_unapproved_or_stale_correction_never_creates_output(self):
        plan, approved = self.plan()
        before = plan.source.path.read_bytes()
        for choices in ({}, {"unknown": "×"}):
            with self.assertRaises(ValueError):
                api.save_corrected_copy(plan, choices, self.output)
            self.assertFalse(self.output.exists())
        self.ref.write_bytes(REFERENCE + b"\n")
        with self.assertRaisesRegex(ValueError, "参考明细"):
            api.save_corrected_copy(plan, approved, self.output)
        self.assertFalse(self.output.exists())
        self.assertEqual(plan.source.path.read_bytes(), before)

    def test_reference_change_during_audit_discards_staged_copy(self):
        plan, approved = self.plan()
        before = plan.source.path.read_bytes()

        def change_reference(event):
            if event == "写入校订清单及核验记录":
                self.ref.write_bytes(REFERENCE + b"\n")

        with self.assertRaisesRegex(ValueError, "参考明细"):
            api.save_corrected_copy(plan, approved, self.output, change_reference)
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(plan.source.path.read_bytes(), before)
