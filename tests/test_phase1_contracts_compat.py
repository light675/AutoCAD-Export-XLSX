# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""第一阶段第二批拆分（drawing/contracts/* 与 drawing/api/schema.py 转发）的兼容、权限及错误映射回归测试。"""

from __future__ import annotations

import ast
import inspect
import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import mcp
from PIL import Image

import drawing.api.schema as api_schema
import drawing.api.worker as api_worker
import drawing.contracts.codec as contracts_codec
import drawing.contracts.formats as contracts_formats
import drawing.contracts.project as contracts_project
import drawing.mcp.documents as mcp_documents
import drawing.mcp.progress as mcp_progress
import drawing.mcp.workspace as mcp_workspace
from desktop_models import Project
from drawing.mcp.server import create_server
from drawing.mcp.workspace import Workspace
from drawing.millwork.archive import reopen_delivery
from drawing.millwork.evidence import read_feedback
from drawing.millwork.form import load_form
from drawing.naming.provider import ProviderError
from drawing.scans.types import ScanSettings
from tests.test_api import CSV, upload

ROOT = Path(__file__).resolve().parent.parent


def _make_image(fmt: str) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (2, 2), (32, 96, 160)).save(buf, format=fmt)
    return buf.getvalue()


VALID_PNG = _make_image("PNG")
VALID_JPG = _make_image("JPEG")


class Batch2StructureAndIdentityTests(unittest.TestCase):
    def test_invalid_identity_and_schema_reexports(self):
        self.assertIs(api_schema.Invalid, contracts_codec.Invalid)
        self.assertIs(api_worker.Invalid, contracts_codec.Invalid)
        self.assertTrue(issubclass(contracts_codec.Invalid, ValueError))
        self.assertEqual(contracts_codec.Invalid.__module__, "drawing.contracts.codec")

        codec_names = ("Invalid", "check", "decode", "edits", "encode", "flag", "numeric", "string")
        for name in codec_names:
            self.assertIs(getattr(api_schema, name), getattr(contracts_codec, name), name)
            self.assertIn(name, api_schema.__all__)

        format_names = (
            "CABINET",
            "MAX_BODY",
            "MAX_FILE",
            "MAX_RESULT",
            "MIB",
            "REFERENCES",
            "RESERVED",
            "SOURCE",
            "TABLE",
        )
        for name in format_names:
            self.assertIs(getattr(api_schema, name), getattr(contracts_formats, name), name)
            self.assertIn(name, api_schema.__all__)

        self.assertIs(mcp_documents.CABINET, contracts_formats.CABINET)
        self.assertIs(mcp_documents.REFERENCES, contracts_formats.REFERENCES)
        self.assertIs(mcp_documents.TABLE, contracts_formats.TABLE)
        self.assertIs(mcp_documents.project_from, contracts_project.project_from)
        self.assertIs(mcp_workspace.RESERVED, contracts_formats.RESERVED)
        self.assertIs(mcp_workspace.SOURCE, contracts_formats.SOURCE)
        self.assertIs(mcp_progress.decode, contracts_codec.decode)
        self.assertIs(mcp_progress.encode, contracts_codec.encode)

        # HTTP 入口保留上传与 logo 注入包装，不直接等同无协议版本
        self.assertIsNot(api_schema.project_from, contracts_project.project_from)
        self.assertEqual(
            list(inspect.signature(api_schema.project_from).parameters),
            ["data", "folder"],
        )
        self.assertEqual(
            list(inspect.signature(contracts_project.project_from).parameters),
            ["data", "folder", "save_logo"],
        )

    def test_ast_dependency_directions_and_migrated_callers(self):
        forbidden = ("drawing.api", "drawing.mcp", "desktop_app", "PySide6", "PyQt")
        for rel in (
            "drawing/contracts/__init__.py",
            "drawing/contracts/formats.py",
            "drawing/contracts/codec.py",
            "drawing/contracts/project.py",
        ):
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertFalse(alias.name.startswith(forbidden), f"{rel} 反向导入 {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertFalse(mod.startswith(forbidden), f"{rel} 反向导入 {mod}")

        migrated = {
            "drawing/mcp/documents.py": {"drawing.contracts.formats", "drawing.contracts.project"},
            "drawing/mcp/workspace.py": {"drawing.contracts.formats"},
            "drawing/mcp/progress.py": {"drawing.contracts.codec"},
            "drawing/millwork/archive.py": {"drawing.contracts.codec"},
            "drawing/millwork/evidence.py": {"drawing.contracts.codec"},
            "drawing/millwork/form.py": {"drawing.contracts.codec"},
        }
        for rel, expected_mods in migrated.items():
            tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            imported_contracts = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    self.assertNotEqual(mod, "drawing.api.schema", f"{rel} 仍导入 drawing.api.schema")
                    if mod.startswith("drawing.contracts"):
                        imported_contracts.add(mod)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(
                            alias.name, "drawing.api.schema", f"{rel} 仍导入 drawing.api.schema"
                        )
            self.assertTrue(expected_mods <= imported_contracts, f"{rel} 缺少预期导入 {expected_mods}")


class Batch2CodecAndProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_codec_roundtrip_and_strict_validation(self):
        sample = {"公司": "样板厂", "count": 3, "flag": True, "sizes": [1200, 410.5]}
        raw = contracts_codec.encode(sample)
        self.assertEqual(raw, api_schema.encode(sample))
        self.assertEqual(contracts_codec.decode(raw), sample)
        self.assertEqual(api_schema.decode(raw), sample)

        for bad_payload, pattern in [
            (b'{"a":1,"a":2}', "重复字段"),
            (b'{"x":NaN}', "有限值"),
            (b'{"x":Infinity}', "有限值"),
            (b"[1,2,3]", "JSON 对象"),
            (b"\xff\xfe", "UTF-8 JSON"),
            (b"{broken", "UTF-8 JSON"),
        ]:
            with self.subTest(bad_payload=bad_payload):
                with self.assertRaisesRegex(api_schema.Invalid, pattern):
                    contracts_codec.decode(bad_payload)

        with self.assertRaises(ValueError):
            contracts_codec.encode({"x": float("nan")})

        with patch.object(contracts_codec, "MAX_RESULT", 16):
            with self.assertRaisesRegex(api_schema.Invalid, "64 MiB"):
                contracts_codec.encode({"text": "超过上限的一段测试内容"})

        # check / flag / string / numeric / edits
        contracts_codec.check({"a": 1}, {"a", "b"}, {"a"}, "测试")
        with self.assertRaises(api_schema.Invalid):
            contracts_codec.check({"a": 1, "c": 2}, {"a", "b"}, {"a"}, "测试")
        with self.assertRaises(api_schema.Invalid):
            contracts_codec.check({}, {"a"}, {"a"}, "测试")

        self.assertFalse(contracts_codec.flag({}, "ok"))
        self.assertTrue(contracts_codec.flag({"ok": True}, "ok"))
        for bad_flag in (1, 0, "true", None):
            with self.assertRaises(api_schema.Invalid):
                contracts_codec.flag({"ok": bad_flag}, "ok")

        self.assertEqual(contracts_codec.string("行1\n行2\t说明", "备注", 20), "行1\n行2\t说明")
        for bad_str in ("a\x00b", "a\x07b", "a\x7fb", "a\ud800b", "x" * 6, 123):
            with self.assertRaises(api_schema.Invalid):
                contracts_codec.string(bad_str, "名称", 5)

        self.assertTrue(contracts_codec.numeric(0))
        self.assertTrue(contracts_codec.numeric(-1e12))
        for bad_num in (True, False, float("inf"), float("nan"), 1e12 + 1, "10"):
            self.assertFalse(contracts_codec.numeric(bad_num), repr(bad_num))

        self.assertEqual(contracts_codec.edits({}), (None, {}))
        valid_id = "a" * 64
        self.assertEqual(
            contracts_codec.edits({"document_id": valid_id, "changes": {"S1R1": "左侧板"}}, required=True),
            (valid_id, {"S1R1": "左侧板"}),
        )
        for bad_edit, req in [
            ({}, True),
            ({"changes": {"S1R1": "左侧板"}}, False),
            ({"document_id": valid_id}, False),
            ({"document_id": "bad", "changes": {"S1R1": "左侧板"}}, False),
            ({"document_id": valid_id, "changes": {"S1R1": "x" * 81}}, False),
        ]:
            with self.assertRaises(api_schema.Invalid):
                contracts_codec.edits(bad_edit, required=req)

    def test_project_conversion_and_logo_boundaries(self):
        payload = {
            "company": "测试木作厂",
            "customer": "甲方乙",
            "unit": "mm",
            "layouts": ["Model", "Layout1"],
            "frame_layers": ["图框"],
            "part_layers": ["板件"],
            "prices": {"平方": 188.5, "米": 35},
            "sheet_size": [2440, 1220],
            "note": "含备注" * 20,
            "scan": {
                "rotation": "90",
                "tile": True,
                "pdf_text": False,
                "threshold": 0.45,
                "first": 1,
                "last": 3,
                "dpi": 300,
            },
        }
        p_contract = contracts_project.project_from(payload)
        p_http = api_schema.project_from(payload, self.root)
        self.assertIsInstance(p_contract, Project)
        self.assertEqual(p_contract, p_http)
        self.assertFalse(p_contract.save_csv)
        self.assertEqual(p_contract.layouts, ("Model", "Layout1"))
        self.assertEqual(p_contract.sheet_size, (2440, 1220))
        self.assertIsInstance(p_contract.scan, ScanSettings)
        self.assertEqual(p_contract.scan.rotation, "90")
        self.assertTrue(p_contract.scan.tile)
        self.assertFalse(p_contract.scan.pdf_text)

        # 不允许客户端开启 save_csv 或传入非法类型
        for bad_project in [
            {"save_csv": True},
            {"layouts": ["L"] * 101},
            {"prices": {"平方": True}},
            {"sheet_size": [2440]},
            {"sheet_size": [2440, True]},
            {"scan": {"dpi": True}},
            {"scan": {"threshold": True}},
            {"note": "a" * 1001},
            {"company": "a" * 201},
        ]:
            with self.subTest(bad_project=bad_project):
                with self.assertRaises(api_schema.Invalid):
                    contracts_project.project_from(bad_project)

        # 无协议 contracts.project_from 默认拒绝 logo（即使传了 folder 但未注入 save_logo）
        logo_upload = upload(VALID_PNG, name="brand.png")
        with self.assertRaisesRegex(api_schema.Invalid, "本机上传接口"):
            contracts_project.project_from({"logo": logo_upload})
        with self.assertRaisesRegex(api_schema.Invalid, "本机上传接口"):
            contracts_project.project_from({"logo": logo_upload}, self.root)

        # HTTP 入口允许合法 PNG / JPG / JPEG 且 <= 4 MiB
        for fname, content in [("brand.png", VALID_PNG), ("mark.jpg", VALID_JPG), ("mark2.JPEG", VALID_JPG)]:
            sub = self.root / f"ok-{fname}"
            sub.mkdir()
            proj = api_schema.project_from({"logo": upload(content, name=fname)}, sub)
            saved = Path(proj.logo)
            self.assertEqual(saved, sub / "logo" / fname)
            self.assertEqual(saved.read_bytes(), content)

        # HTTP logo 边界：恰好 4 MiB 允许，4 MiB + 1 字节拒绝
        exact_4m_dir = self.root / "exact-4m"
        exact_4m_dir.mkdir()
        exact_4m = b"\x89PNG\r\n\x1a\n" + b"0" * (4 * contracts_formats.MIB - 8)
        proj_4m = api_schema.project_from({"logo": upload(exact_4m, name="exact.png")}, exact_4m_dir)
        self.assertEqual(Path(proj_4m.logo).stat().st_size, 4 * contracts_formats.MIB)

        over_4m_dir = self.root / "over-4m"
        over_4m_dir.mkdir()
        over_4m = exact_4m + b"1"
        with self.assertRaisesRegex(api_schema.Invalid, "超限|单文件限制"):
            api_schema.project_from({"logo": upload(over_4m, name="over.png")}, over_4m_dir)
        self.assertFalse((over_4m_dir / "logo").exists())

        # 不支持的 logo 扩展名、空内容、非法路径、保留名、坏 Base64 均拒绝
        for bad_logo in [
            upload(b"GIF89a", name="anim.gif"),
            upload(b"<svg/>", name="vec.svg"),
            upload(b"BM", name="img.bmp"),
            upload(VALID_PNG, name="../escape.png"),
            upload(VALID_PNG, name="CON.png"),
            upload(VALID_PNG, name=".hidden.png"),
            {"filename": "empty.png", "data": ""},
            {"filename": "bad.png", "data": "%%%not-base64%%%"},
        ]:
            sub = self.root / f"bad-{abs(hash(str(bad_logo))) % 100000}"
            sub.mkdir(exist_ok=True)
            with self.subTest(bad_logo=bad_logo["filename"]):
                with self.assertRaises(api_schema.Invalid):
                    api_schema.project_from({"logo": bad_logo}, sub)
                self.assertFalse((sub / "logo").exists())

    def test_file_permission_boundaries_http_and_mcp(self):
        # HTTP save_file 默认拒绝 DWG，仅在 CAD_EXPORT_API_DWG=1 时允许
        dwg_dir = self.root / "dwg-blocked"
        dwg_dir.mkdir()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAD_EXPORT_API_DWG", None)
            with self.assertRaisesRegex(api_schema.Invalid, "未启用 DWG"):
                api_schema.save_file(dwg_dir, upload(b"AC1032", name="plan.dwg"))
        self.assertFalse((dwg_dir / "source").exists())

        dwg_ok_dir = self.root / "dwg-allowed"
        dwg_ok_dir.mkdir()
        with patch.dict(os.environ, {"CAD_EXPORT_API_DWG": "1"}):
            saved = api_schema.save_file(dwg_ok_dir, upload(b"AC1032", name="plan.dwg"))
            self.assertEqual(saved.read_bytes(), b"AC1032")

        # 保留设备名在 HTTP 与 MCP 均被统一拦截
        ws_dir = self.root / "ws"
        ws_dir.mkdir()
        space = Workspace(ws_dir)
        for reserved in ("CON.csv", "AUX.dxf", "NUL.csv", "COM1.csv", "LPT2.dxf"):
            with self.subTest(reserved=reserved):
                with self.assertRaises(api_schema.Invalid):
                    api_schema.save_file(self.root / f"res-{reserved}", upload(CSV, name=reserved))
                with self.assertRaises(ValueError):
                    space.source(reserved)

        # MCP _project 显式拒绝 logo（无论路径字符串还是上传对象）
        for logo_val in ("logo.png", str(self.root / "logo.png"), upload(VALID_PNG, name="logo.png")):
            with self.assertRaisesRegex(ValueError, "MCP 不接收标志文件或路径"):
                mcp_documents._project({"logo": logo_val})


class Batch2ErrorMappingAndCallerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _exec(self, route: str, payload: bytes, *, model=None):
        req_dir = self.root / f"req-{abs(hash((route, payload[:32], id(payload)))) % 100000}"
        req_dir.mkdir(exist_ok=True)
        status, body = api_worker.execute(route, payload, req_dir, model=model)
        return status, json.loads(body.decode("utf-8"))

    def test_http_worker_error_mapping_preserves_invalid_identity(self):
        # 1. contracts.codec.Invalid -> HTTP 400
        status, body = self._exec("/v1/parse", b'{"file":1,"file":2}')
        self.assertEqual(status, 400)
        self.assertIn("重复字段", body["error"]["message"])

        # 2. contracts.project.Invalid -> HTTP 400
        payload_bad_proj = contracts_codec.encode(
            {"file": upload(CSV, name="cut.csv"), "project": {"sheet_size": [100]}}
        )
        status, body = self._exec("/v1/parse", payload_bad_proj)
        self.assertEqual(status, 400)
        self.assertIn("sheet_size", body["error"]["message"])

        # 3. api.schema._save_logo Invalid -> HTTP 400
        payload_bad_logo = contracts_codec.encode(
            {
                "file": upload(CSV, name="cut.csv"),
                "project": {"logo": upload(b"GIF89a", name="bad.gif")},
            }
        )
        status, body = self._exec("/v1/parse", payload_bad_logo)
        self.assertEqual(status, 400)

        # 4. 合法 PNG logo 走 /v1/parse -> HTTP 200
        payload_ok_logo = contracts_codec.encode(
            {
                "file": upload(CSV, name="cut.csv"),
                "project": {"company": "测试厂", "logo": upload(VALID_PNG, name="ok.png")},
            }
        )
        status, body = self._exec("/v1/parse", payload_ok_logo)
        self.assertEqual(status, 200)
        self.assertEqual(body["counts"]["total"], 2)

        # 5. Project.validate() ValueError -> HTTP 422（不冒充 400）
        payload_bad_unit = contracts_codec.encode(
            {"file": upload(CSV, name="cut.csv"), "project": {"unit": "km"}}
        )
        status, body = self._exec("/v1/parse", payload_bad_unit)
        self.assertEqual(status, 422)

        # 6. ProviderError -> 502, MemoryError -> 413, unexpected RuntimeError -> 500
        with patch.object(api_worker, "dispatch", side_effect=ProviderError("模型不可达")):
            status, body = self._exec("/v1/parse", b"{}")
            self.assertEqual(status, 502)
            self.assertIn("模型不可达", body["error"]["message"])

        with patch.object(api_worker, "dispatch", side_effect=MemoryError()):
            status, body = self._exec("/v1/parse", b"{}")
            self.assertEqual(status, 413)

        with patch.object(api_worker, "dispatch", side_effect=RuntimeError("boom")):
            status, body = self._exec("/v1/parse", b"{}")
            self.assertEqual(status, 500)

    async def test_mcp_error_mapping_rejects_logo_and_invalid_project_cleanly(self):
        (self.root / "cut.csv").write_bytes(CSV)
        server = create_server(Workspace(self.root, allow_output=False, share_details=False))
        async with mcp.Client(server, read_timeout_seconds=30) as client:
            res_logo = await client.call_tool(
                "parse_document", {"filename": "cut.csv", "project": {"logo": "brand.png"}}
            )
            self.assertTrue(res_logo.is_error)
            self.assertIn("MCP 不接收标志文件或路径", str(res_logo.content))

            res_bad = await client.call_tool(
                "parse_document", {"filename": "cut.csv", "project": {"sheet_size": [100]}}
            )
            self.assertTrue(res_bad.is_error)
            self.assertIn("sheet_size", str(res_bad.content))
            self.assertNotIn(str(self.root), str(res_bad.content))

            res_ok = await client.call_tool(
                "parse_document", {"filename": "cut.csv", "project": {"company": "测试厂"}}
            )
            self.assertFalse(res_ok.is_error, str(res_ok.content))
            self.assertEqual(res_ok.structured_content["counts"]["total"], 2)

    def test_migrated_millwork_and_progress_callers_use_shared_codec(self):
        # millwork/form.py load_form (含 UTF-8 BOM 与重复字段拦截)
        dup_form = self.root / "dup_form.json"
        dup_form.write_bytes(b'\xef\xbb\xbf{"a":1,"a":2}')
        with self.assertRaises(api_schema.Invalid):
            load_form(dup_form)

        # millwork/evidence.py read_feedback (含 UTF-8 BOM 正常解析与重复字段/NaN 拦截)
        ok_fb = self.root / "ok_fb.json"
        ok_fb.write_bytes(b'\xef\xbb\xbf{"audit_id":"x","model":"m","notes":[]}')
        self.assertEqual(read_feedback(ok_fb), {"audit_id": "x", "model": "m", "notes": []})
        bad_fb = self.root / "bad_fb.json"
        bad_fb.write_bytes(b'{"audit_id":"x","audit_id":"y"}')
        with self.assertRaises(api_schema.Invalid):
            read_feedback(bad_fb)

        # millwork/archive.py reopen_delivery (损坏/重复键 出图记录.json)
        delivery = self.root / "delivery"
        delivery.mkdir()
        (delivery / "出图记录.json").write_bytes(b'{"files":{},"files":{}}')
        with self.assertRaises(api_schema.Invalid):
            reopen_delivery(delivery)

        # mcp/progress.py _digest & _read 使用共享 codec
        digest = mcp_progress._digest({"checkpoint": "c1", "notes": []})
        self.assertEqual(len(digest), 64)
        ws_dir = self.root / "prog-ws"
        cp_name = "分批复核_20260101_000000_abcdef01"
        cp_dir = ws_dir / "图纸出表成果" / cp_name
        cp_dir.mkdir(parents=True)
        (cp_dir / "复核进度.json").write_bytes(b'{"checkpoint":"a","checkpoint":"b"}')
        with self.assertRaises(api_schema.Invalid):
            mcp_progress._read(Workspace(ws_dir), cp_name, "k", "m", 2)


if __name__ == "__main__":
    unittest.main()
