# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""使用自动分配的回环端口和虚构内容测试 Python / HTTP 接口。"""

from __future__ import annotations

import base64
import hashlib
import json
import tempfile
import unittest
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from drawing.api import Project, analyze, export_document
from drawing.api.protocol import POST_ROUTES, dispatch
from drawing.api.schema import Invalid, decode, project_from, save_file
from drawing.api.server import Service
from drawing.api.spec import specification
from drawing.api.worker import execute
from drawing.naming.provider import Config
from drawing.naming.types import Suggestion
from drawing.pipeline import sample_drawing
from drawing.quote_template import PRINT

CSV = ("编号,名称,长,宽,厚,件数,备注\nA01,,1200,410,18,2,左侧板\nA02,右侧板,1200,410,18,1,双面\n").encode(
    "utf-8-sig"
)


def upload(data=CSV, name="加工.csv"):
    return {"filename": name, "data": base64.b64encode(data).decode("ascii")}


def http(service, route, body=None, *, token=None, headers=None):
    client = HTTPConnection("127.0.0.1", service.port, timeout=80)
    try:
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode()
        settings = {
            "Authorization": "Bearer " + (service.token if token is None else token),
            "Content-Type": "application/json",
        }
        settings.update(headers or {})
        client.request("GET" if body is None else "POST", "/v1/" + route, data, settings)
        response = client.getresponse()
        return response.status, json.loads(response.read())
    finally:
        client.close()


class ApiFiles(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.file = self.folder / "加工.csv"
        self.file.write_bytes(CSV)

    def invoke(self, route, body, model=None):
        with tempfile.TemporaryDirectory(dir=self.folder) as temp:
            return dispatch("/v1/" + route, body, Path(temp), model)

    def test_sdk_analyze_and_approve_never_overwrite(self):
        plan = analyze(self.file)
        self.assertEqual(plan["counts"]["total"], 2)
        self.assertEqual(plan["rows"][0]["suggestion"]["name"], "左侧板")
        self.assertEqual(plan["rows"][1]["quote_row"], 11)
        self.assertNotIn("raw", plan["rows"][0])
        self.assertEqual(len(plan["ai_rows"]), 1)
        out = self.folder / "导出"
        doc = plan["document_id"]
        for key, approval in [(None, {"S1R1": "层板"}), (doc, {"S1R2": "已有"}), (doc, {"S1R1": "=A1"})]:
            with self.assertRaises(ValueError):
                export_document(self.file, out, document_id=key, changes=approval)
            self.assertEqual(list(out.iterdir()), [])
        for _ in range(2):
            result = export_document(
                self.file,
                out,
                Project(company="演示", prices={"平方": 99}),
                document_id=doc,
                changes={"S1R1": "左侧板"},
            )
        self.assertEqual(len(list(out.iterdir())), 2)
        self.assertEqual(self.file.read_bytes(), CSV)
        book = load_workbook(Path(result.folder) / result.workbook)
        self.addCleanup(book.close)
        self.assertEqual(book[PRINT]["C10"].value, "左侧板")
        self.assertEqual(book[PRINT]["M10"].value, "待核")
        self.file.write_bytes(CSV + b"\n")
        with self.assertRaisesRegex(ValueError, "不一致"):
            export_document(self.file, out, document_id=doc, changes={"S1R1": "层板"})

    def test_synthetic_drawing_readable_as_json(self):
        path = self.folder / "柜体.dxf"
        sample_drawing(path)
        plan = analyze(path, include_evidence=True)
        self.assertEqual(plan["counts"]["total"], 8)
        self.assertTrue(plan["evidence"])
        self.assertIn("raw", plan["rows"][0])
        self.assertEqual(len({r["id"] for r in plan["rows"]}), 8)
        json.dumps(plan, allow_nan=False)

    def test_preview_apply_to_csv_with_no_ai(self):
        request = {"file": upload()}
        with patch("drawing.naming.provider._post") as network:
            data = self.invoke("names/preview", request)
            self.assertEqual(len(data["rows"]), 1)
            self.assertEqual(data["rows"][0]["id"], "S1R2")
            approved = {"S1R2": "左侧板"}
            body = {**request, "document_id": data["document_id"], "changes": approved}
            output = self.invoke("names/apply", body)
            self.assertEqual(output["updated_cells"], 1)
            updated = base64.b64decode(output["file"]["data"])
            self.assertEqual(hashlib.sha256(updated).hexdigest(), output["file"]["sha256"])
            self.assertIn('A01,"左侧板"', updated.decode("utf8"))
            with self.assertRaises(ValueError):
                self.invoke("names/apply", {**body, "file": upload(CSV + b"\n")})
            network.assert_not_called()

    def test_model_requires_server_opt_in_consent_and_sanitized_fields(self):
        config = Config("http://localhost", "demo")
        body = {"rows": self.invoke("names/preview", {"file": upload()})["ai_rows"], "consent": True}
        with patch("drawing.naming.provider._post") as model:
            with self.assertRaises(Invalid):
                self.invoke("names/suggest", body)
            for data in (
                {"file": upload()},
                {"consent": False},
                {"url": "http://localhost"},
                {"rows": [{"notes": "原文"}]},
            ):
                with self.assertRaises(ValueError):
                    self.invoke("names/suggest", body | data, config)
            model.assert_not_called()
            model.return_value = {"S1R2": Suggestion("S1R2", "左侧板", 0.7, "AI 建议", "")}
            result = self.invoke("names/suggest", body, config)
            self.assertEqual(result["suggestions"][0]["name"], "左侧板")
            self.assertEqual(result["unresolved"], [])
            model.assert_called_once()

    def test_structure_assembly_and_design(self):
        design = {"width": 900, "depth": 520, "height": 1920, "shelves": 4}
        first = self.invoke(
            "cabinets/check", {"design": design, "include_model": True, "include_excel": True}
        )
        self.assertTrue(first["inferred"])
        self.assertGreater(first["contacts"], 0)
        self.assertTrue(base64.b64decode(first["file"]["data"]).startswith(b"PK"))
        assembly = first["assembly"]
        assembly["panels"][1]["center"] = assembly["panels"][0]["center"]
        second = self.invoke("cabinets/check", {"assembly": assembly, "options": {"swing": False}})
        self.assertTrue(any(f["severity"] == "高" for f in second["findings"]))
        with self.assertRaises(ValueError):
            self.invoke("cabinets/check", {"assembly": assembly, "design": design})

    def test_name_and_project_validation(self):
        for name in (
            "../a.csv",
            "..\\a.csv",
            "/a.csv",
            "NUL.csv",
            "com1.xlsx",
            "C:report.csv",
            "x.txt",
            " .csv",
            "a.xlsm",
        ):
            with self.subTest(name=name), self.assertRaises(Invalid):
                save_file(self.folder, upload(name=name))
        for vals in (
            {"logo": "C:\\logo.png"},
            {"output": "here"},
            {"save_csv": True},
            {"frame_layers": "Model"},
            {"prices": {"平方": True}},
            {"sheet_size": [1]},
            {"scan": {"dpi": True}},
            {"scan": {"other": "x"}},
        ):
            with self.subTest(opts=vals), self.assertRaises(ValueError):
                project_from(vals, self.folder)
        for raw in (b"[]", b'{"a":1,"a":"b"}', b'{"f":NaN}', b"\x00not-json"):
            with self.assertRaises(Invalid):
                decode(raw)
        status, body = execute("/v1/parse", b'{"file":{"filename":"b.csv","data":"***"}}', self.folder)
        self.assertEqual(status, 400)
        self.assertNotIn(str(self.folder), body.decode())

    def test_spec_matches_routes(self):
        spec = specification(9001)
        self.assertEqual(spec["servers"][0]["url"], "http://127.0.0.1:9001")
        self.assertEqual({k for k, v in spec["paths"].items() if "post" in v}, POST_ROUTES)
        self.assertEqual(spec["security"], [{"bearerAuth": []}])
        json.dumps(spec, allow_nan=False)


class HttpContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.api = Service(port=0, workdir=self.root).start()
        self.addCleanup(self.api.close)

    def test_port_auth_headers_limits_and_lifecycle(self):
        api = self.api
        self.assertTrue(api.running)
        self.assertEqual(http(api, "health")[0], 200)
        self.assertEqual(http(api, "openapi.json")[1], specification(api.port))
        self.assertEqual(http(api, "health", token="invalid")[0], 401)
        for headers in (
            {"Host": "other.example"},
            {"Origin": "http://localhost"},
            {"Sec-Fetch-Site": "same-origin"},
        ):
            self.assertEqual(http(api, "health", headers=headers)[0], 403)
        self.assertEqual(http(api, "health?token=bad")[0], 404)
        self.assertEqual(http(api, "names/suggest", {"consent": True})[0], 403)
        self.assertEqual(http(api, "parse", {}, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(http(api, "parse", {}, headers={"Content-Length": "52000000"})[0], 413)
        self.assertEqual(http(api, "parse", {}, headers={"Content-Encoding": "gzip"})[0], 400)
        with api.server.job_lock:
            self.assertEqual(http(api, "parse", {})[0], 429)
        api.close()
        self.assertFalse(api.running)
        with self.assertRaises(ValueError):
            Service(token="password")

    def test_live_parse_confirm_export_and_clean(self):
        data = {"file": upload()}
        code, parts = http(self.api, "parse", data)
        self.assertEqual(code, 200, parts.get("error"))
        self.assertEqual(len(parts["rows"]), 2)
        code, response = http(
            self.api,
            "export",
            {
                **data,
                "document_id": parts["document_id"],
                "changes": {"S1R1": "左侧板"},
                "project": {"company": "示例厂", "customer": "客户甲"},
            },
        )
        self.assertEqual(code, 200, response.get("error"))
        book = load_workbook(BytesIO(base64.b64decode(response["file"]["data"])))
        self.addCleanup(book.close)
        self.assertEqual(book[PRINT]["C10"].value, "左侧板")
        self.assertEqual(book[PRINT]["J4"].value, "示例厂")
        self.assertEqual(book[PRINT]["C4"].value, "客户甲")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_stop_in_flight_cleans_request_and_child(self):
        import threading
        import time

        before = []

        def start():
            try:
                before.append(http(self.api, "parse", {"file": upload()})[0])
            except (ConnectionError, OSError):
                before.append("closed")

        task = threading.Thread(target=start, daemon=True)
        task.start()
        deadline = time.monotonic() + 10
        while not list(self.root.glob("cad-request-*/request.json")) and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(self.api.server.job_lock.locked())
        self.api.close()
        task.join(3)
        self.assertFalse(task.is_alive())
        self.assertIn(before[0], ["closed", 503])
        self.assertFalse(list(self.root.iterdir()))

    def test_timeout_and_cancel_clean_files(self):
        self.api.server.job_timeout = 0.001
        response = http(self.api, "parse", {"file": upload()})
        self.assertEqual(response[0], 504)
        self.assertFalse(list(self.root.iterdir()))
        self.assertTrue(self.api.running)
        self.api.server.stopping.set()
        self.api.close()
        self.assertFalse(list(self.root.iterdir()))
