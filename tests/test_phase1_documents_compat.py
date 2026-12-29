# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""第一阶段首批拆分（drawing/documents.py）的接口契约、跨入口一致性与边界回归测试。"""

from __future__ import annotations

import ast
import base64
import inspect
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

import drawing.api as api_pkg
import drawing.api.documents as api_docs
import drawing.api.protocol as api_protocol
import drawing.documents as shared_docs
import drawing.mcp.documents as mcp_docs
from desktop_models import Project
from drawing import examples
from drawing.api.schema import Invalid
from drawing.api.server import Service
from drawing.cabinet.checks import check_assembly
from drawing.mcp.workspace import Workspace
from drawing.pipeline import sample_drawing
from tests.test_api import CSV, http, upload

ROOT = Path(__file__).resolve().parent.parent


def _workbook_cells(data: bytes) -> dict[str, dict[str, object]]:
    book = load_workbook(BytesIO(data))
    try:
        return {
            ws.title: {
                cell.coordinate: cell.value
                for row in ws.iter_rows()
                for cell in row
                if cell.value is not None
            }
            for ws in book.worksheets
        }
    finally:
        book.close()


class _FakeMcpServer:
    def prompt(self, **_kwargs):
        return lambda fn: fn


def _register_mcp_tools(workspace: Workspace) -> dict[str, object]:
    tools: dict[str, object] = {}

    def expose(_label, **_kwargs):
        def decorator(fn):
            tools[fn.__name__] = fn
            return fn

        return decorator

    mcp_docs.register(_FakeMcpServer(), expose, workspace)
    return tools


class Batch1ContractTests(unittest.TestCase):
    def test_identity_and_reexports(self):
        self.assertEqual(api_docs.__all__, ["analyze", "export_document", "trial_assembly"])
        for name in ("analyze", "export_document", "trial_assembly"):
            shared_fn = getattr(shared_docs, name)
            self.assertEqual(shared_fn.__module__, "drawing.documents")
            self.assertIs(getattr(api_docs, name), shared_fn)
            self.assertIs(getattr(api_pkg, name), shared_fn)
            self.assertIs(getattr(api_protocol, name), shared_fn)
        self.assertIs(mcp_docs.analyze, shared_docs.analyze)
        self.assertIs(mcp_docs.export_document, shared_docs.export_document)
        self.assertFalse(hasattr(mcp_docs, "trial_assembly"))

    def test_import_directions_via_ast(self):
        shared_tree = ast.parse((ROOT / "drawing" / "documents.py").read_text(encoding="utf-8"))
        forbidden_prefixes = ("drawing.api", "drawing.mcp", "desktop_app", "PySide6", "PyQt")
        for node in ast.walk(shared_tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(
                        alias.name.startswith(forbidden_prefixes),
                        f"共享模块出现反向或界面导入: {alias.name}",
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                self.assertFalse(
                    module.startswith(forbidden_prefixes),
                    f"共享模块出现反向或界面导入: {module}",
                )

        mcp_tree = ast.parse((ROOT / "drawing" / "mcp" / "documents.py").read_text(encoding="utf-8"))
        imported_from_shared = set()
        for node in ast.walk(mcp_tree):
            if isinstance(node, ast.ImportFrom) and node.module == "drawing.api.documents":
                self.fail("drawing/mcp/documents.py 不应再直接导入 drawing.api.documents")
            if isinstance(node, ast.ImportFrom) and node.module == "drawing.documents":
                imported_from_shared.update(alias.name for alias in node.names)
        self.assertEqual(imported_from_shared, {"analyze", "export_document"})

    def test_public_signatures_preserved(self):
        expected = {
            "analyze": [
                ("source", inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.empty),
                ("project", inspect.Parameter.POSITIONAL_OR_KEYWORD, None),
                ("reference", inspect.Parameter.KEYWORD_ONLY, None),
                ("include_evidence", inspect.Parameter.KEYWORD_ONLY, False),
                ("progress", inspect.Parameter.KEYWORD_ONLY, "callable"),
            ],
            "export_document": [
                ("source", inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.empty),
                ("output", inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.empty),
                ("project", inspect.Parameter.POSITIONAL_OR_KEYWORD, None),
                ("changes", inspect.Parameter.KEYWORD_ONLY, None),
                ("document_id", inspect.Parameter.KEYWORD_ONLY, None),
                ("progress", inspect.Parameter.KEYWORD_ONLY, "callable"),
            ],
            "trial_assembly": [
                ("source", inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.empty),
                ("trial_id", inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.empty),
                ("project", inspect.Parameter.POSITIONAL_OR_KEYWORD, None),
                ("joint", inspect.Parameter.KEYWORD_ONLY, None),
                ("rear", inspect.Parameter.KEYWORD_ONLY, True),
            ],
        }
        for func_name, spec in expected.items():
            sig = inspect.signature(getattr(shared_docs, func_name))
            params = list(sig.parameters.values())
            self.assertEqual(len(params), len(spec), func_name)
            for param, (exp_name, exp_kind, exp_default) in zip(params, spec):
                self.assertEqual(param.name, exp_name)
                self.assertEqual(param.kind, exp_kind)
                if exp_default == "callable":
                    self.assertTrue(callable(param.default))
                    self.assertIsNone(param.default("progress"))
                else:
                    self.assertEqual(param.default, exp_default)


class Batch1CrossEntryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_csv_parse_and_export_match_across_sdk_http_and_mcp(self):
        src = self.root / "cut.csv"
        src.write_bytes(CSV)

        sdk_shared = shared_docs.analyze(src)
        sdk_compat = api_docs.analyze(src)
        self.assertEqual(sdk_shared, sdk_compat)
        self.assertEqual([r["id"] for r in sdk_shared["rows"]], ["S1R1", "S1R2"])
        self.assertEqual([r["quote_row"] for r in sdk_shared["rows"]], [10, 11])
        self.assertNotIn("evidence", sdk_shared)
        self.assertNotIn("raw", sdk_shared["rows"][0])

        http_parse_dir = self.root / "http-parse"
        http_parse_dir.mkdir()
        http_preview = api_protocol.dispatch("/v1/parse", {"file": upload(name="cut.csv")}, http_parse_dir)
        self.assertEqual(http_preview, sdk_shared)

        mcp_private = _register_mcp_tools(Workspace(self.root, allow_output=True, share_details=False))
        mcp_page = mcp_private["parse_document"]("cut.csv", offset=0, limit=80)
        self.assertEqual(mcp_page["document_id"], sdk_shared["document_id"])
        self.assertEqual(mcp_page["counts"], sdk_shared["counts"])
        self.assertEqual(mcp_page["total"], 2)
        self.assertFalse(mcp_page["more"])
        expected_visible = [
            {
                "id": r["id"],
                "quote_row": r["quote_row"],
                "mm": r["mm"],
                "qty": r["qty"],
                "missing": r["missing"],
                "status": r["status"],
            }
            for r in sdk_shared["rows"]
        ]
        self.assertEqual(mcp_page["rows"], expected_visible)

        sdk_verbose = shared_docs.analyze(src, include_evidence=True)
        self.assertIn("evidence", sdk_verbose)
        self.assertIn("raw", sdk_verbose["rows"][0])
        mcp_verbose = _register_mcp_tools(Workspace(self.root, allow_output=True, share_details=True))
        mcp_v_page = mcp_verbose["parse_document"]("cut.csv", offset=0, limit=80)
        self.assertEqual(mcp_v_page["document_id"], sdk_verbose["document_id"])
        self.assertEqual(mcp_v_page["rows"], sdk_verbose["rows"])

        doc_id = sdk_shared["document_id"]
        changes = {"S1R1": "左侧板"}
        project_dict = {"company": "兼容测试厂", "customer": "客户乙"}
        project_obj = Project(company="兼容测试厂", customer="客户乙")

        sdk_out = self.root / "sdk-out"
        res_shared = shared_docs.export_document(
            src, sdk_out, project_obj, changes=changes, document_id=doc_id
        )
        res_compat = api_docs.export_document(
            src, sdk_out, project_obj, changes=changes, document_id=doc_id
        )
        self.assertEqual(len(list(sdk_out.iterdir())), 2)
        self.assertNotEqual(res_shared.folder, res_compat.folder)

        http_exp_dir = self.root / "http-export"
        http_exp_dir.mkdir()
        http_exp = api_protocol.dispatch(
            "/v1/export",
            {
                "file": upload(name="cut.csv"),
                "document_id": doc_id,
                "changes": changes,
                "project": project_dict,
            },
            http_exp_dir,
        )

        mcp_exp = mcp_private["export_workbook"](
            "cut.csv",
            project=project_dict,
            document_id=doc_id,
            changes=changes,
            confirmed=True,
        )
        mcp_book = self.root / "图纸出表成果" / mcp_exp["folder"] / mcp_exp["workbook"]

        live_workdir = self.root / "live-http"
        live_workdir.mkdir()
        with Service(port=0, workdir=live_workdir) as service:
            code, live_exp = http(
                service,
                "export",
                {
                    "file": upload(name="cut.csv"),
                    "document_id": doc_id,
                    "changes": changes,
                    "project": project_dict,
                },
            )
        self.assertEqual(code, 200, live_exp.get("error"))
        self.assertEqual(list(live_workdir.iterdir()), [])

        self.assertEqual(res_shared.counts, res_compat.counts)
        self.assertEqual(res_shared.counts, http_exp["counts"])
        self.assertEqual(res_shared.counts, mcp_exp["counts"])
        self.assertEqual(res_shared.counts, live_exp["counts"])

        cells_shared = _workbook_cells((Path(res_shared.folder) / res_shared.workbook).read_bytes())
        cells_compat = _workbook_cells((Path(res_compat.folder) / res_compat.workbook).read_bytes())
        cells_http = _workbook_cells(base64.b64decode(http_exp["file"]["data"]))
        cells_live = _workbook_cells(base64.b64decode(live_exp["file"]["data"]))
        cells_mcp = _workbook_cells(mcp_book.read_bytes())
        self.assertEqual(cells_shared, cells_compat)
        self.assertEqual(cells_shared, cells_http)
        self.assertEqual(cells_shared, cells_live)
        self.assertEqual(cells_shared, cells_mcp)
        self.assertEqual(src.read_bytes(), CSV)

    def test_dxf_parse_and_export_match_across_sdk_http_and_mcp(self):
        dxf_path = self.root / "样板柜体.dxf"
        sample_drawing(dxf_path)
        dxf_bytes = dxf_path.read_bytes()

        sdk_preview = shared_docs.analyze(dxf_path, include_evidence=True)
        self.assertEqual(sdk_preview["counts"]["total"], 8)
        self.assertTrue(sdk_preview["evidence"])

        http_dir = self.root / "http-dxf"
        http_dir.mkdir()
        http_preview = api_protocol.dispatch(
            "/v1/parse",
            {"file": upload(dxf_bytes, name=dxf_path.name), "include_evidence": True},
            http_dir,
        )
        self.assertEqual(http_preview, sdk_preview)

        mcp_tools = _register_mcp_tools(Workspace(self.root, allow_output=True, share_details=True))
        mcp_page = mcp_tools["parse_document"](dxf_path.name, offset=0, limit=80)
        self.assertEqual(mcp_page["document_id"], sdk_preview["document_id"])
        self.assertEqual(mcp_page["counts"], sdk_preview["counts"])
        self.assertEqual(mcp_page["rows"], sdk_preview["rows"])

        sdk_res = shared_docs.export_document(dxf_path, self.root / "dxf-sdk-out")
        http_exp_dir = self.root / "http-dxf-exp"
        http_exp_dir.mkdir()
        http_res = api_protocol.dispatch(
            "/v1/export", {"file": upload(dxf_bytes, name=dxf_path.name)}, http_exp_dir
        )
        mcp_res = mcp_tools["export_workbook"](dxf_path.name)
        mcp_book = self.root / "图纸出表成果" / mcp_res["folder"] / mcp_res["workbook"]

        self.assertEqual(sdk_res.counts, http_res["counts"])
        self.assertEqual(sdk_res.counts, mcp_res["counts"])
        cells_sdk = _workbook_cells((Path(sdk_res.folder) / sdk_res.workbook).read_bytes())
        cells_http = _workbook_cells(base64.b64decode(http_res["file"]["data"]))
        cells_mcp = _workbook_cells(mcp_book.read_bytes())
        self.assertEqual(cells_sdk, cells_http)
        self.assertEqual(cells_sdk, cells_mcp)
        self.assertEqual(dxf_path.read_bytes(), dxf_bytes)

    def test_trial_assembly_matches_between_shared_compat_and_http(self):
        trial_path = examples.create_examples(self.root, "trial") / examples.TRIAL
        preview = shared_docs.analyze(trial_path)
        self.assertEqual(len(preview["trial_candidates"]), 2)
        candidate = preview["trial_candidates"][1]
        self.assertEqual(candidate["summary"]["净宽差(mm)"], 24)

        asm_shared = shared_docs.trial_assembly(trial_path, candidate["id"])
        asm_compat = api_docs.trial_assembly(trial_path, candidate["id"])
        self.assertEqual(len(asm_shared.panels), 8)
        self.assertEqual(
            [(p.code, p.kind, p.size, p.center) for p in asm_shared.panels],
            [(p.code, p.kind, p.size, p.center) for p in asm_compat.panels],
        )

        http_dir = self.root / "http-trial"
        http_dir.mkdir()
        http_resp = api_protocol.dispatch(
            "/v1/cabinets/check",
            {
                "file": upload(trial_path.read_bytes(), name=trial_path.name),
                "trial": {"id": candidate["id"], "confirmed": True},
            },
            http_dir,
        )
        report = check_assembly(asm_shared)
        self.assertEqual(http_resp["panels"], len(asm_shared.panels))
        self.assertEqual(
            {f["rule"] for f in http_resp["findings"]},
            {f.rule for f in report.findings},
        )
        self.assertEqual({f.rule for f in report.findings}, {"板件干涉", "超出外廓"})


class Batch1ErrorAndGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.csv = self.root / "cut.csv"
        self.csv.write_bytes(CSV)

    def test_invalid_approvals_and_plain_export_semantics(self):
        preview = shared_docs.analyze(self.csv)
        doc_id = preview["document_id"]
        out = self.root / "out"
        out.mkdir()

        for bad_id, bad_changes in [
            (None, {"S1R1": "左侧板"}),
            ("0" * 64, {"S1R1": "左侧板"}),
            (doc_id, {"S1R2": "已有名称不可覆盖"}),
            (doc_id, {"S1R1": "=SUM(A1)"}),
        ]:
            with self.subTest(bad_id=bad_id, bad_changes=bad_changes):
                with self.assertRaises(ValueError):
                    shared_docs.export_document(self.csv, out, document_id=bad_id, changes=bad_changes)
                self.assertEqual(list(out.iterdir()), [])

        http_bad = self.root / "http-bad"
        http_bad.mkdir()
        with self.assertRaises(Invalid):
            api_protocol.dispatch(
                "/v1/export", {"file": upload(name="cut.csv"), "changes": {"S1R1": "左侧板"}}, http_bad
            )

        mcp_tools = _register_mcp_tools(Workspace(self.root, allow_output=True, share_details=False))
        with self.assertRaises(ValueError):
            mcp_tools["export_workbook"](
                "cut.csv", document_id=doc_id, changes={"S1R1": "左侧板"}, confirmed=False
            )
        with self.assertRaises(ValueError):
            mcp_tools["export_workbook"]("cut.csv", changes={"S1R1": "左侧板"}, confirmed=True)
        self.assertFalse((self.root / "图纸出表成果").exists())

        with self.assertRaises(ValueError):
            mcp_tools["parse_document"]("cut.csv", section="materials")
        with self.assertRaises(ValueError):
            mcp_tools["parse_document"]("cut.csv", project={"logo": "logo.png"})
        with self.assertRaises(ValueError):
            mcp_tools["parse_document"]("cut.csv", offset=-1)
        with self.assertRaises(ValueError):
            mcp_tools["parse_document"]("cut.csv", limit=81)

        # 无补名的普通导出不强制要求 document_id
        plain = shared_docs.export_document(self.csv, out)
        self.assertTrue((Path(plain.folder) / plain.workbook).is_file())

    def test_trial_assembly_rejects_stale_id_and_modified_source(self):
        trial_path = examples.create_examples(self.root, "trial") / examples.TRIAL
        preview = shared_docs.analyze(trial_path)
        valid_id = preview["trial_candidates"][0]["id"]
        with self.assertRaisesRegex(ValueError, "重新解析"):
            shared_docs.trial_assembly(trial_path, "0" * 64)
        trial_path.write_bytes(trial_path.read_bytes() + b"\r\n")
        with self.assertRaisesRegex(ValueError, "重新解析"):
            shared_docs.trial_assembly(trial_path, valid_id)


if __name__ == "__main__":
    unittest.main()
