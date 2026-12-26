# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""模拟已完成的几何测量，使用官方 MCP 客户端验证分批复核与跨会话恢复。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mcp

from drawing.dwg import _fingerprint
from drawing.mcp.progress import append_notes, collect_notes
from drawing.mcp.server import create_server
from drawing.mcp.workspace import FOLDER, Workspace
from drawing.millwork.evidence import audit_id
from drawing.millwork.inspection import Measure, Reading, compare


def measured(n):
    source = Reading([Measure(f"G{i + 1:04d}", "测试板", 1200, 300, 18, 1) for i in range(n)])
    audit = compare(source, source)
    audit.dxf_id, audit.dwg_id = "a" * 64, "b" * 64
    notes = [{"code": p.code, "conclusion": "需复核", "reason": "测试数据，不供生产。"} for p in source.parts]
    return audit, notes


class Checkpoints(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.space = Workspace(Path(tmp.name), allow_output=True, allow_dwg=True)
        self.audit, self.notes = measured(187)
        self.key = audit_id(self.audit)

    def add(self, notes, checkpoint=""):
        return append_notes(self.space, self.audit, self.key, "测试", notes, checkpoint)

    def test_resume_out_of_order_and_fork(self):
        self.assertEqual(self.add([])["remaining"], 187)
        self.assertFalse((self.space.root / FOLDER).exists())
        first = self.add(self.notes[80:160])
        self.assertEqual(first["next_offset"], 0)
        self.assertEqual(len(first["pending_codes"]), 80)
        second = self.add(self.notes[:80], first["checkpoint"])
        self.assertEqual(second["next_offset"], 160)
        self.assertEqual(second, self.add([], second["checkpoint"]))
        self.assertEqual(self.space.files()["job_count"], 2)
        with self.assertRaisesRegex(ValueError, "27 个"):
            collect_notes(self.space, self.audit, self.key, "测试", second["checkpoint"])
        updated = self.add(self.notes[160:], second["checkpoint"])
        self.assertTrue(updated["ready_to_submit"])
        self.assertEqual(
            collect_notes(self.space, self.audit, self.key, "测试", updated["checkpoint"]), self.notes
        )
        self.assertEqual(first, self.add([], first["checkpoint"]))

    def test_reject_duplicate_unknown_bad_reason_and_stale(self):
        first = self.add(self.notes[:2])["checkpoint"]
        for notes in (
            self.notes[:1],
            [self.notes[3]] * 2,
            self.notes[:81],
            [{**self.notes[3], "reason": " "}],
            [{**self.notes[3], "code": "G0900"}],
        ):
            with self.assertRaises(ValueError):
                self.add(notes, first)
        for where in ("../invalid", "全屋出图_" + first.split("_", 1)[1]):
            with self.assertRaises(ValueError):
                self.add([], where)
        with self.assertRaisesRegex(ValueError, "不匹配"):
            append_notes(self.space, self.audit, self.key, "另一模型", [], first)
        self.audit.dxf_id = "c" * 64
        with self.assertRaisesRegex(ValueError, "已变化"):
            self.add([], first)
        with self.assertRaisesRegex(ValueError, "不匹配"):
            append_notes(self.space, self.audit, audit_id(self.audit), "测试", [], first)
        self.assertEqual(self.space.files()["job_count"], 1)

    def test_changed_or_missing_parent(self):
        first = self.add(self.notes[:2])["checkpoint"]
        last = self.add(self.notes[2:4], first)["checkpoint"]
        source = self.space.checkpoint(first)
        source.write_bytes(source.read_bytes().replace("测试数据".encode(), "别的内容".encode()))
        with self.assertRaisesRegex(ValueError, "进度已变化"):
            self.add([], last)
        source.rename(source.with_suffix(".old"))
        with self.assertRaises(ValueError):
            self.add([], last)


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_resume_and_finish(self):
        audit, notes = measured(5)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        files = (root / "配套.dxf", root / "配套.dwg")
        for f in files:
            f.write_bytes(f.suffix.encode())
        audit.dxf_id, audit.dwg_id = [_fingerprint(p).hex() for p in files]
        space = Workspace(root, allow_output=True, allow_dwg=True)
        params = {"dxf": files[0].name, "dwg": files[1].name, "audit_id": audit_id(audit), "model": "模拟"}
        async with mcp.Client(create_server(Workspace(root, allow_dwg=True))) as client:
            self.assertNotIn("stage_dwg_review", {t.name for t in (await client.list_tools()).tools})
        with patch("drawing.mcp.millwork.inspect_pair", return_value=audit):
            async with mcp.Client(create_server(space)) as client:
                one = await client.call_tool("stage_dwg_review", {**params, "notes": notes[1:]})
                self.assertFalse(one.is_error)
                self.assertNotIn("测试数据", str(one.content))
                params["checkpoint"] = one.structured_content["checkpoint"]
            async with mcp.Client(create_server(space)) as client:
                status = await client.call_tool("stage_dwg_review", {**params, "notes": []})
                self.assertEqual(status.structured_content["pending_codes"], ["G0001"])
                self.assertTrue((await client.call_tool("submit_dwg_review", params)).is_error)
                final = await client.call_tool("stage_dwg_review", {**params, "notes": notes[:1]})
                params["checkpoint"] = final.structured_content["checkpoint"]
                with patch("drawing.millwork.workflow.inspect_pair", return_value=audit) as fresh:
                    result = await client.call_tool("submit_dwg_review", params)
                fresh.assert_called_once()
                self.assertFalse(result.is_error, str(result.content))
                self.assertEqual(result.structured_content["verification"]["AI待核"], 5)
                folder = space.job(result.structured_content["folder"], {"成品复核"})
                self.assertTrue((folder / "AI复核意见.json").is_file())
                self.assertTrue((folder / "03_交叉核验与AI复核.xlsx").is_file())
