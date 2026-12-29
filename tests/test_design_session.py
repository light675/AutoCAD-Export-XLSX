# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""真实 MCP SDK、模拟服务与本机回环 HTTP 下的端到端验证。"""

import base64
import io
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import ezdxf
from PIL import Image, PngImagePlugin

from drawing.ai_transport import Config, ProviderError
from drawing.assistant.model import DEEPSEEK_MODEL, DEEPSEEK_URL, Model, default_config, function
from drawing.assistant.session import Request, run_design
from drawing.mcp.workspace import FOLDER, Workspace
from drawing.millwork import workflow
from drawing.millwork.pictures import picture
from drawing.sketch.service import DRAWING
from tests.test_design_sources import TEXT, _Fixture

CONFIG = Config(DEEPSEEK_URL, DEEPSEEK_MODEL, "sample-only")
NOTES = {"decision": "reviewed", "note": "局部样件需本人核对。"}
PHOTO_TEXT = """项目 尺寸依据 方案
墙面 W01，房间 玄关，墙面位置 右墙，宽 3200，高 2600，前方净空 2900
柜体 C01，墙号 W01，左距 150，底高 0，宽 1540，高 2350，深 580，竖隔板数 1，门缝 2，做4扇门，每格3层板，首扇铰链左"""


def response(name, params):
    tool = {
        "type": "function",
        "id": "fixture",
        "function": {"name": name, "arguments": json.dumps(params, ensure_ascii=False)},
    }
    return json.dumps(
        {
            "choices": [
                {"finish_reason": "tool_calls", "message": {"role": "assistant", "tool_calls": [tool]}}
            ],
            "usage": {"prompt_tokens": 70, "completion_tokens": 12},
        },
        ensure_ascii=False,
    ).encode()


class Service(_Fixture, unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.prepare()
        self.work = Workspace(self.root, True, False, True)
        self.out = self.root / FOLDER
        self.req = Request(TEXT, self.ref.name, self.bom.name)

    def test_offline_and_manual_gate(self):
        progress = []
        result = run_design(self.work, self.req, progress=progress.append)
        self.assertEqual(result["phase"], "待确认")
        self.assertTrue(result["sample"]["verification"]["matches"])
        self.assertEqual(
            result["events"],
            [
                "cad_status",
                "preview_design_sources",
                "draw_design_sample",
                "recheck_design_sample",
                "preview_drawing",
            ],
        )
        self.assertEqual(len(result["events"]), len(progress))
        self.assertIsNone(result["model"])
        self.assertNotIn("user_code", str(result))
        self.assertNotIn(str(self.root), str(result))
        self.assertTrue((self.out / result["job"]["folder"] / workflow.SAMPLE_PDF).exists())
        self.assertFalse(any(self.out.rglob("*.dwg")))

    def test_ask_conflict_and_review_never_write(self):
        result = run_design(self.work, Request(TEXT + "，宽1500", self.ref.name, self.bom.name))
        self.assertIn("1500", str(result["questions"]))
        self.assertNotIn("draw_design_sample", result["events"])
        work = Workspace(self.root, share_details=True)
        review = run_design(work, Request(TEXT, self.ref.name, self.bom.name, mode="review"))
        self.assertEqual(review["phase"], "已审查")
        self.assertIn("review_drawing", review["events"])
        self.assertFalse(self.out.exists())
        for scope in (work, Workspace(self.root, True)):
            with self.assertRaises(ValueError):
                run_design(scope, self.req)
        with self.assertRaises(ValueError):
            run_design(self.work, self.req, cancelled=lambda: True)
        self.assertFalse(self.out.exists())

    def test_standard_and_nonstandard_draw_and_completion(self):
        sketch = run_design(self.work, Request("画矩形 800×600"))
        self.assertEqual(
            sketch["events"][-4:], ["review_drawing", "complete_drawing", "review_drawing", "preview_drawing"]
        )
        self.assertEqual(sketch["first_review"]["additions"], 2)
        self.assertEqual(sketch["review"]["dimensions"], 2)
        saved = self.out / sketch["job"]["folder"] / DRAWING
        self.assertEqual(len(ezdxf.readfile(saved).modelspace().query("DIMENSION")), 2)
        review = run_design(self.work, Request("核对", sketch["job"]["folder"], mode="review"))
        self.assertEqual(review["phase"], "已审查")
        doc = ezdxf.new("R2018", units=4)
        doc.modelspace().add_lwpolyline([(0, 0), (0, 90), (30, 90), (30, 0)], close=True)
        doc.saveas(self.ref)
        done = run_design(self.work, Request("请补标", self.ref.name, mode="complete"))
        self.assertEqual(done["job"]["change_count"], 2)
        self.assertEqual(len(ezdxf.readfile(self.ref).modelspace()), 1)

    def test_local_http_model_calls_real_mcp_no_approval_or_paths(self):
        requests = []
        replies = [
            response("preview_design_sources", {"items": [], "appearance": ""}),
            response("draw_design_sample", {}),
            response("record_review", NOTES),
        ]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, body))
                raw = replies.pop(0)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                local = Config("http://127.0.0.1:" + str(server.server_port), "fixture-v4")
                result = run_design(self.work, self.req, config=local, consent=True)
            finally:
                server.shutdown()
                thread.join(5)
        self.assertEqual(len(requests), 3)
        decision, review = [json.loads(payload["messages"][-1]["content"]) for _, payload in requests[1:]]
        evidence = review["evidence"]
        self.assertEqual(decision["sample_codes"], evidence["sample_codes"])
        self.assertCountEqual(
            decision["sample_codes"],
            [p["code"] for p in evidence["parts"] for _ in range(p["measured_count"])],
        )
        geometry = evidence["cabinet_mm"]
        self.assertNotIn("customer", geometry)
        self.assertNotIn("notes", geometry)
        self.assertEqual(geometry["body_depth"], geometry["depth"] - geometry["front"] - geometry["back"])
        self.assertEqual(evidence["dxf"]["missing_dimensions"], 0)
        self.assertEqual(evidence["dxf"]["measured_pieces"], len(decision["sample_codes"]))
        self.assertEqual(result["model"]["input_tokens"], 210)
        self.assertEqual(result["model"]["output_tokens"], 36)
        self.assertEqual(result["opinion"], NOTES)
        self.assertEqual(result["phase"], "待确认")
        for path, body in requests:
            self.assertEqual(path, "/v1/chat/completions")
            self.assertNotIn("thinking", body)
            self.assertEqual(len(body["messages"]), 2)
            for forbidden in (
                str(self.root),
                "approve_and_draw",
                "user_code",
                "参考.dxf",
                "材料.csv",
                "试画校样.pdf",
            ):
                self.assertNotIn(forbidden, str(body))
        self.assertNotIn("首扇靠墙", str(requests[-1]))

    def test_remote_image_and_metadata(self):
        path = self.root / "立面.png"
        meta = PngImagePlugin.PngInfo()
        meta.add_text("test", "PRIVATE-METADATA")
        Image.new("RGB", (2000, 500), "#ebd9ad").save(path, pnginfo=meta)
        data = picture(path, include_image=True)
        raw = base64.b64decode(data["data"])
        self.assertNotIn(b"PRIVATE-METADATA", raw)
        self.assertEqual(Image.open(io.BytesIO(raw)).size, (1280, 320))
        self.assertFalse(
            run_design(self.work, Request(TEXT, path.name, self.bom.name))["design"]["check"][
                "ready_for_sample"
            ]
        )
        replies = [
            response("preview_design_sources", {"items": [], "appearance": "暖色分格"}),
            response("draw_design_sample", {}),
            response("record_review", NOTES),
        ]
        with patch("drawing.assistant.model.post_json", side_effect=replies) as post:
            result = run_design(
                self.work,
                Request(PHOTO_TEXT, path.name, self.bom.name, send_preview=True),
                config=CONFIG,
                consent=True,
            )
        self.assertEqual(result["phase"], "待确认", str(result.get("questions")))
        self.assertEqual(result["appearance"], "暖色分格")
        first = post.call_args_list[0].args[1]
        self.assertEqual(first["model"], "deepseek-flash")
        self.assertEqual(first["thinking"], {"type": "disabled"})
        self.assertIn("data:image/jpeg;base64,", str(first["messages"]))
        self.assertNotIn("sample-only", str(result))
        self.assertNotIn("sample-only", str(first))

    def test_model_only_uses_bound_tools(self):
        with patch("drawing.assistant.model.post_json") as post:
            with self.assertRaises(ProviderError):
                run_design(self.work, self.req, config=CONFIG)
            post.assert_not_called()
            for reply in (
                response("approve_and_draw", {}),
                response("preview_design_sources", {"items": [], "appearance": "", "reference": "bad.dxf"}),
                response("draw_sketch", {"operations": []}),
                b"not-json",
                b'{"choices":[],"choices":[]}',
            ):
                post.return_value = reply
                with self.subTest(reply=reply), self.assertRaises(ProviderError):
                    run_design(self.work, self.req, config=CONFIG, consent=True)
            post.return_value = response("draw_sketch", {"operations": [{"op": "delete", "target": "A"}]})
            with self.assertRaises(ProviderError):
                run_design(
                    self.work, Request("补上框", self.ref.name, mode="complete"), config=CONFIG, consent=True
                )
        self.assertFalse(self.out.exists())

    def test_new_sketch_from_tool_call_and_review_hold(self):
        tool = response("draw_sketch", {"operations": [{"op": "circle", "center": [10, 20], "radius": 30}]})
        hold = response("record_review", {"decision": "hold", "note": "请确认孔位"})
        with patch("drawing.assistant.model.post_json", side_effect=[tool, hold]):
            r = run_design(self.work, Request("圆心 10,20 半径 30"), config=CONFIG, consent=True)
        self.assertEqual(r["phase"], "待复核")
        self.assertEqual(r["review"]["types"], {"CIRCLE": 1})
        self.assertTrue((self.out / r["job"]["folder"] / DRAWING).exists())

    def test_aborted_review_preserves_copy_as_unverified(self):
        answers = [
            response("preview_design_sources", {"items": [], "appearance": ""}),
            response("draw_design_sample", {}),
            ProviderError("模拟断线"),
        ]
        with patch("drawing.assistant.model.post_json", side_effect=answers):
            r = run_design(self.work, self.req, config=CONFIG, consent=True)
        self.assertEqual(r["phase"], "待复核")
        self.assertTrue((self.out / r["job"]["folder"] / workflow.SAMPLE_DXF).exists())
        self.assertIn("模拟断线", r["message"])
        self.assertNotIn("approve_and_draw", r["events"])

    def test_separate_endpoint_secret_and_limit(self):
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "fixture"}, clear=True):
            self.assertEqual(default_config().api_key, "fixture")
            with patch.dict("os.environ", {"CAD_EXPORT_AI_BASE_URL": "https://example.org"}):
                self.assertFalse(default_config().api_key)
        with patch("drawing.assistant.model.post_json") as post, self.assertRaises(ProviderError):
            Model(CONFIG, True, calls=6).invoke("", {}, [function("test", "test")])
        post.assert_not_called()
