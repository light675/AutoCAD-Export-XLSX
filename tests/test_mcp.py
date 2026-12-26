# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用真实 SDK 进行会话测试，原生 DWG 引擎与模型均不参与这些用例。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import mcp

from drawing import examples
from drawing.api import brief_template, make_sample, plan_house
from drawing.mcp.server import create_server
from drawing.mcp.workspace import FOLDER, Workspace, configuration
from drawing.millwork import workflow
from drawing.millwork.fields import example
from drawing.millwork.form import load_form, save_json


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.space = Workspace(self.root)

    def test_scope(self):
        for name in ("a.csv", "b.dwg", ".env", "draft.json", "a.exe", "~$临时.xlsx"):
            (self.root / name).write_bytes(b"1")
        (self.root / "empty.csv").touch()
        (self.root / "d").mkdir()
        (self.root / "d" / "inner.dxf").write_bytes(b"42")
        self.assertEqual(self.space.files()["total"], 2)
        self.assertEqual(Workspace(self.root, allow_dwg=True).files()["total"], 3)
        self.assertEqual(self.space.source("a.csv"), (self.root / "a.csv").resolve())
        for invalid in (
            "b.dwg",
            ".env",
            "empty.csv",
            "a.exe",
            "d/inner.dxf",
            "d\\inner.dxf",
            "../a.csv",
            "a.csv:copy.csv",
            str(self.root / "a.csv"),
            "~$临时.xlsx",
            "NUL.dxf",
            "a.csv.",
        ):
            with self.subTest(name=invalid), self.assertRaises(ValueError):
                self.space.source(invalid)
        with self.assertRaises(ValueError):
            self.space.outputs(create=True)
        self.assertFalse((self.root / FOLDER).exists())
        with self.assertRaises(ValueError):
            self.space.sample("全屋出图_20260101_000000_abcdef01")
        with self.assertRaises(ValueError):
            self.space.files(limit=0)
        with self.assertRaises(ValueError):
            Workspace(Path(self.root.anchor))

    def test_hardlinks_are_not_opened(self):
        first = self.root / "a.csv"
        first.write_bytes(b"1")
        try:
            (self.root / "b.csv").hardlink_to(first)
        except OSError:
            self.skipTest("测试目录所在文件系统不支持硬链接")
        self.assertEqual(self.space.files()["total"], 0)

    def test_frozen_client_config(self):
        app = self.root / "我的应用" / "图纸出表.exe"
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(app)):
            info = configuration(self.root, write=True, dwg=True)["mcpServers"]["cad-export"]
        self.assertEqual(info["command"], str(app.with_name("图纸出表MCP.exe")))
        self.assertEqual(
            info["args"], ["--mcp", "--workspace", str(self.root), "--allow-output", "--allow-dwg"]
        )
        self.assertNotIn("env", info)
        self.assertFalse(plan_house(brief_template()).brief.ready)
        self.assertIs(make_sample, workflow.make_sample)


class Protocol(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def client(self, **permissions):
        return mcp.Client(create_server(Workspace(self.root, **permissions)), read_timeout_seconds=40)

    async def call(self, session, name, **kwargs):
        result = await session.call_tool(name, kwargs)
        self.assertFalse(result.is_error, str(result.content)[:400])
        return result.structured_content

    async def test_coordinates_require_explicit_detail_sharing(self):
        for dwg in (True, False):
            for details in (False, True):
                async with self.client(allow_dwg=dwg, share_details=details) as c:
                    names = {t.name for t in (await c.list_tools()).tools}
                    self.assertEqual("measure_dwg" in names, dwg)
                    self.assertEqual("compare_views" in names, dwg and details)
                    self.assertEqual("inspect_piece" in names, dwg and details)
                    self.assertEqual("query_entities" in names, details)
                    self.assertNotIn("submit_dwg_review", names)
                    self.assertNotIn("approve_and_draw", names)
                    self.assertNotIn("plan_stock", names)

    async def test_default_read_only(self):
        async with self.client() as c:
            tools = (await c.list_tools()).tools
            self.assertIn("cad_status", {t.name for t in tools})
            self.assertTrue(all(t.annotations.read_only_hint for t in tools))
            self.assertFalse((await self.call(c, "cad_status"))["write"])
            self.assertTrue((await c.call_tool("parse_document", {"filename": "../no.dxf"})).is_error)
            self.assertTrue((await c.get_prompt("millwork_interview", {"request": "想做门套"})).messages)
            self.assertTrue((await c.read_resource("woodwork://requirements/fields")).contents)
            self.assertFalse((await self.call(c, "check_brief", brief={}))["ready_for_sample"])
        self.assertEqual(list(self.root.iterdir()), [])

    async def test_preview_speech_and_check_only_requested_fields(self):
        async with self.client() as c:
            source = "柜体 C01，墙号 W01，高宽深 2.35×1.6×0.58米，门扇数 4"
            preview = await self.call(c, "preview_brief_text", text=source, limit=2)
            self.assertTrue(preview["more"])
            self.assertEqual(preview["draft"]["cabinets"][0]["width"], 1600)
            self.assertTrue(preview["check"]["next_questions"])
            self.assertEqual(preview["total"], 6)
            items = [
                dict(section="cabinets", field=k, value=v, row=1, line=1)
                for k, v in [("width", "2.35"), ("height", "2.35"), ("depth", "0.58"), ("id", "C01")]
            ]
            checked = await self.call(c, "preview_brief_text", text=source, items=items)
            self.assertEqual(checked["rejected"], 1)
            self.assertNotIn("width", checked["draft"]["cabinets"][0])
            self.assertEqual(checked["unparsed_count"], 2)
            self.assertTrue((await c.call_tool("preview_brief_text", {"text": source, "limit": 0})).is_error)
        self.assertFalse(list(self.root.iterdir()))

    async def test_incomplete_scope_cannot_appear_ready_from_other_complete_objects(self):
        from drawing.millwork.interview import SAMPLE

        async with self.client() as c:
            raw = SAMPLE.replace("宽 1540，高 2350，总深 580", "柜宽大概 1540 左右")
            preview = await self.call(c, "preview_brief_text", text=raw, limit=1)
            self.assertFalse(preview["check"]["ready_for_sample"])
            self.assertEqual(preview["omitted_count"], 1)
            self.assertIn("C01", preview["omitted_objects"][0])
            self.assertIn("C01", preview["check"]["next_questions"][0]["ask"])
            self.assertEqual(preview["draft"]["cabinets"], [])
            full = await self.call(c, "preview_brief_text", text=SAMPLE, limit=1)
            self.assertTrue(full["check"]["ready_for_sample"])
            self.assertEqual(full["omitted_objects"], [])
            self.assertEqual(full["check"]["total_pieces"], 37)
        self.assertFalse(list(self.root.iterdir()))

    async def test_issue_paging_and_private_brief_prompts(self):
        incomplete = {
            "project": {"customer": "仅在文件里的文字"},
            "cabinets": [{"id": f"C{i}"} for i in range(50)],
        }
        async with self.client(allow_output=True) as c:
            saved = await self.call(c, "write_brief", brief=incomplete)
            self.assertGreater(saved["issue_count"], 600)
            self.assertEqual(len(saved["issues"]), 40)
            self.assertEqual(len(saved["next_questions"]), 5)
            self.assertTrue(saved["more"])
            page = await self.call(c, "check_brief", source=saved["folder"], offset=40, limit=3)
            self.assertEqual(page["issue_count"], saved["issue_count"])
            self.assertNotIn("仅在文件里的文字", str(page))
            self.assertNotIn("next_questions", page)
            self.assertEqual(len(page["issues"]), 3)
            self.assertEqual(set(page["issues"][0]), {"level", "field"})
            self.assertTrue((await c.call_tool("check_brief", {"brief": {}, "offset": -1})).is_error)

    async def test_file_privacy_and_pages(self):
        data = example()
        data["project"]["title"] = "保密标题"
        save_json(data, self.root / "test.json")
        (self.root / "cut.csv").write_text(
            "编号,名称,长,宽,厚,数量\nB01,隐私侧板,780,300,18,1\nB02,层板,740,290,18,2\n",
            encoding="utf-8-sig",
        )
        for verbose in (False, True):
            async with self.client(share_details=verbose) as c:
                d = await self.call(c, "check_brief", source="test.json")
                self.assertEqual("保密标题" in str(d), verbose)
                self.assertIn("C01", [u["id"] for u in d["components"]])
                page = await self.call(c, "parse_document", filename="cut.csv", limit=1)
                self.assertEqual("隐私侧板" in str(page), verbose)
                self.assertEqual(len(page["rows"]), 1)
                self.assertTrue(page["more"])
                self.assertEqual(
                    (await self.call(c, "parse_document", filename="cut.csv", offset=1))["document_id"],
                    page["document_id"],
                )
                self.assertTrue(
                    (await c.call_tool("parse_document", {"filename": "cut.csv", "limit": 81})).is_error
                )
                self.assertTrue(
                    (
                        await c.call_tool(
                            "parse_document", {"filename": "cut.csv", "project": {"logo": "remote.png"}}
                        )
                    ).is_error
                )

    async def test_raw_details_are_a_separate_permission(self):
        import ezdxf

        path = self.root / "定位.dxf"
        doc = ezdxf.new()
        doc.layers.new("样板图层")
        doc.modelspace().add_text("试验柜", dxfattribs={"layer": "样板图层", "insert": (100, 80)})
        doc.saveas(path)
        for allowed in (False, True):
            async with self.client(share_details=allowed) as c:
                tools = (await c.list_tools()).tools
                self.assertEqual("query_entities" in {t.name for t in tools}, allowed)
                info = await self.call(c, "inspect_cad", filename=path.name)
                self.assertEqual("样板图层" in str(info), allowed)
                self.assertNotIn("试验柜", str(info))
                if not allowed:
                    continue
                kwargs = dict(
                    filename=path.name,
                    source_sha256=info["source_sha256"],
                    contains="试验",
                    kinds=["TEXT"],
                    box=[90, 70, 110, 90],
                )
                row = (await self.call(c, "query_entities", **kwargs))["rows"][0]
                self.assertEqual(row["xyz"], [100, 80, 0])
                self.assertEqual(row["text"], "试验柜")
                for bad in (
                    dict(filename="../定位.dxf"),
                    dict(limit=51),
                    dict(expand_blocks="yes"),
                    dict(filename="a.dwg"),
                ):
                    self.assertTrue((await c.call_tool("query_entities", {**kwargs, **bad})).is_error)

    async def test_copy_requires_user_and_current_file(self):
        examples._names(self.root)
        src = self.root / examples.TARGET
        original = src.read_bytes()
        async with self.client(allow_output=True, share_details=True) as c:
            preview = await self.call(c, "preview_names", filename=src.name, reference=examples.REFERENCE)
            row = next(i for i in preview["rows"] if i["code"] == "G01")
            args = dict(filename=src.name, document_id=preview["document_id"], changes={row["id"]: "左侧板"})
            for flag in (False, 1, "yes", "true"):
                self.assertTrue((await c.call_tool("apply_names", {**args, "confirmed": flag})).is_error)
            self.assertFalse((self.root / FOLDER).exists())
            output = await self.call(c, "apply_names", confirmed=True, **args)
            self.assertTrue((self.root / FOLDER / output["folder"] / output["file"]).is_file())
            self.assertEqual(src.read_bytes(), original)
            src.write_bytes(original + b" ")
            self.assertTrue((await c.call_tool("apply_names", {**args, "confirmed": True})).is_error)
            self.assertEqual(len(list((self.root / FOLDER).iterdir())), 1)

    async def test_update_preview_writes_no_files_or_customer_data_without_permission(self):
        brief = example()
        path = save_json(brief, self.root / "旧稿.json")
        before = path.read_bytes()
        args = dict(
            source=path.name,
            brief_id=plan_house(brief).brief.digest,
            additions={"cabinets": [{"id": "C01", "width": 1500}]},
        )
        async with self.client() as c:
            self.assertNotIn("preview_brief_edits", {t.name for t in (await c.list_tools()).tools})
        async with self.client(share_details=True) as c:
            preview = await self.call(c, "preview_brief_edits", **args)
            self.assertEqual(preview["changes"][0]["before"], 1540)
            self.assertTrue(preview["check"]["ready_for_sample"])
            self.assertNotEqual(preview["original_id"], preview["check"]["brief_id"])
            self.assertEqual(preview["proposed"]["cabinets"][0]["width"], 1500)
            self.assertTrue(
                (await c.call_tool("preview_brief_edits", {**args, "brief_id": "stale"})).is_error
            )
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [path])

    async def test_changed_word_cannot_be_silently_ignored(self):
        from drawing.millwork.form import save_form

        draft = example()
        async with self.client(allow_output=True, share_details=True) as c:
            job = await self.call(c, "write_brief", brief=draft)
            root = self.root / FOLDER / job["folder"]
            doc = root / "需求书.docx"
            updated = example()
            updated["project"]["title"] = "新版本"
            current = save_form(updated, self.root / "定稿.docx")
            doc.write_bytes(current.read_bytes())
            disagreement = await c.call_tool("check_brief", {"source": job["folder"]})
            self.assertTrue(disagreement.is_error)
            self.assertIn("不一致", str(disagreement.content))
            separate = await self.call(c, "check_brief", source=current.name)
            self.assertEqual(separate["brief"]["project"]["title"], "新版本")

    async def test_catalog_values_are_private_unless_enabled(self):
        from drawing import examples

        samples = examples.create_examples(self.root, "catalog")
        for f in (examples.CATALOG_OLD, examples.CATALOG_NEW):
            (self.root / f).write_bytes((samples / f).read_bytes())
        params = {"before": examples.CATALOG_OLD, "after": examples.CATALOG_NEW, "catalog_only": True}
        for details in (False, True):
            async with self.client(share_details=details) as c:
                changed = await self.call(c, "compare_revisions", **params)
                self.assertEqual(changed["total"], 5)
                self.assertEqual(changed["mode"], "catalog")
                self.assertEqual("白橡饰面" in str(changed), details)
                self.assertEqual("handle" in str(changed), details)
                result = await self.call(c, "compare_revisions", **params, include_same=True, offset=5)
                self.assertEqual(result["total"], 7)
                self.assertEqual([row["number"] for row in result["changes"]], [6, 7])
                err = await c.call_tool("compare_revisions", {**params, "actions_only": True})
                self.assertTrue(err.is_error)

    async def test_revision_actions_keep_reasons_private_by_default(self):
        text = "编号,名称,长,宽,厚,数量,数量来源\nC01,侧板,680,400,18,1,未写默认1\nC02,门板,450,410,18,2,\n"
        (self.root / "first.csv").write_text(text, encoding="utf8")
        (self.root / "second.csv").write_text(
            text.replace("未写默认1", "").replace("410", "412"), encoding="utf8"
        )
        for verbose in (False, True):
            async with self.client(share_details=verbose) as c:
                r = await self.call(
                    c, "compare_revisions", before="first.csv", after="second.csv", actions_only=True
                )
                self.assertEqual(r["total"], 1)
                self.assertEqual(r["action_summary"]["entered"], 1)
                item = r["changes"][0]
                self.assertEqual((item["before"]["action"], item["after"]["action"]), ("待核", "计入"))
                self.assertEqual("未写默认1" in str(item), verbose)

    async def test_sample_and_edited_source(self):
        payload = example()
        async with self.client(allow_output=True, allow_dwg=True) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            self.assertTrue({"measure_dwg", "submit_dwg_review", "approve_and_draw"} <= names)
            draft = await self.call(c, "write_brief", brief=payload)
            folder = self.root / FOLDER / draft["folder"]
            self.assertEqual(
                load_form(folder / "需求书.docx")["project"]["title"], payload["project"]["title"]
            )
            with (
                patch.object(workflow.secrets, "randbelow", return_value=7306051),
                patch.object(
                    workflow, "proof", side_effect=lambda plan, path, code: path.write_bytes(b"sample")
                ),
            ):
                trial = await self.call(c, "draw_sample", source=draft["folder"], owner="C01")
            self.assertEqual(trial["count"], 16)
            self.assertNotIn("07306051", str(trial))
            args = dict(
                sample=trial["folder"],
                brief_id=trial["brief_id"],
                confirmed=True,
                reviewer="示例",
                user_code="07306051",
            )
            with patch.object(workflow.native, "ready", return_value=False) as ready:
                for key, value in (
                    ("confirmed", False),
                    ("confirmed", "true"),
                    ("user_code", ""),
                    ("brief_id", "stale"),
                ):
                    self.assertTrue((await c.call_tool("approve_and_draw", {**args, key: value})).is_error)
                ready.assert_not_called()
                payload["project"]["title"] = "修改后的标题"
                (folder / workflow.BRIEF).write_text(json.dumps(payload), encoding="utf8")
                changed = await c.call_tool("approve_and_draw", args)
                self.assertTrue(changed.is_error)
                self.assertIn("原始需求书", str(changed.content))
                ready.assert_not_called()
        self.assertEqual(len(list((self.root / FOLDER).iterdir())), 2)
