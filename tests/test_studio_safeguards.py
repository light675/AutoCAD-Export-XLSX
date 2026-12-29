# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""设计工作台的授权、取消与校样回归。只连接测试自己创建的回环服务。"""

from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from drawing.ai_transport import MAX_BYTES, Config, ProviderError, post_json_async


class Endpoint:
    def __init__(self, response):
        self.received = threading.Event()
        self.closed = threading.Event()
        self.count = 0
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                endpoint.count += 1
                endpoint.received.set()
                try:
                    if response == "stall":
                        self.connection.settimeout(6)
                        if not self.connection.recv(1):
                            endpoint.closed.set()
                        return
                    if response == "redirect":
                        self.send_response(307)
                        self.send_header("Location", "/other")
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(response)))
                    self.end_headers()
                    self.wfile.write(response)
                except (ConnectionResetError, BrokenPipeError):
                    endpoint.closed.set()
                except TimeoutError:
                    pass

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.config = Config(
            f"http://127.0.0.1:{self.server.server_port}", "demo", "local-ephemeral", timeout=12
        )
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.04,), daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


@unittest.skipUnless(find_spec("httpx2"), "需要安装 requirements-mcp.txt")
class Transport(unittest.TestCase):
    def test_bounded_request_no_redirect_no_secrets(self):
        body = {"stream": False, "model": "demo"}
        for case, expected in (("redirect", "重定向"), (b"x" * (MAX_BYTES + 1), "过大")):
            with self.subTest(error=expected), Endpoint(case) as server:
                with self.assertRaisesRegex(ProviderError, expected) as caught:
                    asyncio.run(post_json_async(server.config, body))
                self.assertEqual(server.count, 1)
                self.assertNotIn(server.config.api_key, str(caught.exception))
        with Endpoint(b"{}") as server:
            with self.assertRaises(ProviderError):
                asyncio.run(post_json_async(server.config, body | {"text": "x" * MAX_BYTES}))
            self.assertEqual(server.count, 0)


@unittest.skipUnless(find_spec("PySide6") and find_spec("mcp"), "需要安装桌面依赖")
class StudioSafeguards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from desktop_app import QApplication, make_app

        cls.app = QApplication.instance() or make_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from desktop_app import Qt, Window

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.w = Window(self.root / "输出", self.root / "company.json", load_company=False)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.s = self.w.studio
        self.addCleanup(self.close_window)

    def close_window(self):
        if self.s.busy:
            self.s.worker.requestInterruption()
            self.wait(lambda: not self.s.busy)
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()

    def wait(self, condition, timeout=35):
        from PySide6.QtCore import QEventLoop, QTimer

        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            loop = QEventLoop()
            QTimer.singleShot(20, loop.quit)
            loop.exec()
        self.assertTrue(condition(), self.s.notice.text())

    def test_cancel_consent_keeps_project_unset_and_disk_untouched(self):
        from PySide6.QtWidgets import QDialog

        from drawing.ui.studio_dialogs import Consent

        self.s.config = Config("https://api.deepseek.com", "demo", "dummy")
        self.s.update_title()
        self.assertEqual(self.s.model.text(), "DeepSeek")
        self.assertEqual(self.w.network_label.text(), "外部模型")
        self.w.settings.api.changed.emit("API · 1111")
        self.assertIn("外部模型", self.w.network_label.text())
        self.w.settings.api.changed.emit("默认离线处理")
        self.assertEqual(self.w.network_label.text(), "外部模型")
        self.s.composer.prompt.setPlainText("画矩形 800×600")
        before = set(self.root.rglob("*"))
        with (
            patch.object(Consent, "exec", return_value=QDialog.Rejected),
            patch.object(self.s, "start") as start,
        ):
            self.s.submit()
            start.assert_not_called()
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertIsNone(self.s.chat.files.root)
        self.assertIn("选择项目", self.s.project.text())

    def test_host_credentials_and_scope(self):
        from drawing.assistant.session import Request
        from drawing.ui.studio_dialogs import Consent, ModelSettings

        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "not-a-real-key"}):
            options = ModelSettings(self.s, None)
            options.kind.setCurrentIndex(1)
            self.assertIn("DEEPSEEK_API_KEY", options.key_source.text())
            self.assertFalse(options.key_source.isHidden())
            options.kind.setCurrentIndex(2)
            options.host.setText("http://127.0.0.1:9876")
            self.assertTrue(options.key_source.isHidden())
            self.assertFalse(options.secret.text())
            options.reject()
        config = Config("http://127.0.0.1", "stub")
        req = Request("练习", "立面.dxf", "板材.csv", owner="C01", use_knowledge=False)
        consent = Consent(self.s, config, req)
        for item in ("自主绘制", req.source, req.materials, req.owner, "仅已采用的规范"):
            self.assertIn(item, consent.scope.text())
        self.assertFalse(consent.images.isChecked())
        consent.reject()

    def test_followup_preserves_words_only_when_filling_missing_attachments(self):
        from drawing.ui.studio_files import Attachments, Conversation, Turn

        original = Attachments(self.root, "参考图.png")
        chat = Conversation(files=original)
        prompt = "两扇门，左铰链"
        chat.append(Turn(original, "draw", prompt, prompt, result={"phase": "待补充"}))
        self.assertEqual(chat.compose(), "")
        chat.change_files(Attachments(self.root, "参考图.png", "样例.csv"))
        self.assertEqual(chat.compose(), prompt)
        chat.draft = "每格三层"
        self.assertEqual(chat.compose(), prompt + "\n" + chat.draft)
        chat.change_files(Attachments(self.root, "另一张图.png", "样例.csv"))
        self.assertEqual(chat.compose(), chat.draft)
        self.assertFalse(chat.context)

    def test_stopping_during_network_wait_closes_socket_and_preserves_draft(self):
        from PySide6.QtWidgets import QAbstractButton, QDialog

        from drawing.ui.studio_dialogs import Consent

        s = self.s
        s.example()
        s.submit()
        self.wait(lambda: not s.busy)
        self.assertTrue(s.cards, s.notice.text())
        words = "再添两个抽屉"
        s.composer.prompt.setPlainText(words)
        with Endpoint("stall") as server, patch.object(Consent, "exec", return_value=QDialog.Accepted):
            s.config = server.config
            s.submit()
            self.wait(server.received.is_set)
            controls = s.cards[0].findChildren(QAbstractButton)
            self.assertTrue(controls)
            self.assertFalse(any(c.isEnabled() for c in controls))
            start = time.monotonic()
            s.composer.send.click()
            self.wait(lambda: not s.busy, timeout=2.5)
            self.assertTrue(server.closed.wait(0.5), "未关闭已发起的连接")
            self.assertLess(time.monotonic() - start, 2.5)
            self.assertEqual(server.count, 1)
        self.assertEqual(s.chat.draft, words)
        self.assertEqual(len(s.chat.turns), 1)
        self.assertTrue(s.cards[0].detail.isEnabled())
        self.assertIn("停止", s.notice.text())

    def test_sample_binding_round_trip_and_formatted_code(self):
        from drawing.ui.studio_dialogs import Approval
        from drawing.ui.studio_files import Attachments

        s = self.s
        s.demo()
        s.submit()
        self.wait(lambda: not s.busy)
        self.assertTrue(s.cards, s.notice.text())
        trial = s.cards[-1].turn
        trial.result["opinion"] = None
        self.assertTrue(trial.can_approve)
        approval = Approval(s, trial)
        approval.name.setText("虚构测试")
        approval.checked.setChecked(True)
        for raw in ("1234 5678", "1234-5678", "12345678", "123456789"):
            approval.code.setText(raw)
            self.assertEqual(approval.submit.isEnabled(), raw != "123456789")
        approval.reject()
        trial.result["design"]["draft"] = None
        trial.checked_sample(current=True)
        self.assertEqual(len(trial.assembly().boards), 4)
        trial.result["sample"]["brief_id"] = "changed"
        with self.assertRaisesRegex(ValueError, "对话不符"):
            trial.checked_sample(current=True)
        with self.assertRaisesRegex(ValueError, "移除材料清单"):
            Attachments(self.root, "绘图草案_20261101_010101_0123abcd", "板材.csv").verify(
                "draw", allow_dwg=False
            )
