# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本机 HTTP 接口的错误响应、文件上传与业务校验。"""

from __future__ import annotations

import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from csv_to_quote_xlsx import create_workbook
from desktop_models import Project
from drawing.api.server import Handler, Service
from drawing.api.worker import execute
from drawing.contracts.codec import decode, encode
from tests.test_api import http, upload
from tests.test_customer import product
from tests.test_phase1_contracts_compat import VALID_PNG


class RejectedRequests(unittest.TestCase):
    def test_discard_is_bounded_by_time_and_size(self):
        handler = object.__new__(Handler)
        conn = handler.connection = Mock(spec=socket.socket)
        conn.recv.side_effect = lambda size: b"x" * size
        with patch("drawing.api.server.time.monotonic", return_value=10.0):
            handler._finish_rejected_post()
        conn.shutdown.assert_called_once_with(socket.SHUT_WR)
        self.assertEqual(sum(c.args[0] for c in conn.recv.call_args_list), 64 * 1024)
        conn.reset_mock()
        with patch("drawing.api.server.time.monotonic", side_effect=[10.0, 10.01, 10.06]):
            handler._finish_rejected_post()
        conn.recv.assert_called_once()
        self.assertAlmostEqual(conn.settimeout.call_args.args[0], 0.04)
        conn.shutdown.side_effect = ConnectionResetError()
        handler._finish_rejected_post()
        conn.recv.assert_called_once()

    def test_rejected_posts_preserve_code_and_body_without_starting_workers(self):
        service = Service(port=0).start()
        self.addCleanup(service.close)
        with patch("drawing.api.server.isolated") as worker:
            with service.server.job_lock:
                cases = (
                    ("names/suggest", {}, 403),
                    ("parse", {"Content-Type": "text/plain"}, 415),
                    ("parse", {"Content-Length": "52000000"}, 413),
                    ("parse", {"Content-Encoding": "gzip"}, 400),
                    ("parse", {}, 429),
                )
                for route, headers, expected in cases:
                    with self.subTest(expected=expected):
                        status, body = http(service, route, {"test": "合成请求"}, headers=headers)
                        self.assertEqual(status, expected)
                        self.assertEqual(body["error"]["status"], expected)
                        self.assertTrue(body["error"]["message"])
            worker.assert_not_called()
        self.assertEqual(http(service, "health")[0], 200)


class LogoContract(unittest.TestCase):
    def test_parse_and_offer_share_upload_and_corruption_errors(self):
        # IDAT 数据不变，仅让校验值失效，确保能打开文件头但无法通过 verify()。
        broken = bytearray(VALID_PNG)
        start = broken.index(b"IDAT")
        size = int.from_bytes(broken[start - 4 : start], "big")
        broken[start + 4 + size] ^= 1
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            book = root / "内部.xlsx"
            create_workbook(root / "合成.dxf", [product(0)], book, project=Project())
            workbook = upload(book.read_bytes(), book.name)
            for filename, content, expected in (
                ("标志.png", VALID_PNG, 200),
                ("标志.gif", VALID_PNG, 400),
                ("标志.jpg", b"x" * (4 * 1024 * 1024 + 1), 400),
                ("标志.png", broken, 422),
            ):
                logo = upload(content, filename)
                for route, data in (
                    ("/v1/parse", {"file": upload(), "project": {"logo": logo}}),
                    ("/v1/offers/preview", {"file": workbook, "logo": logo}),
                ):
                    with self.subTest(route=route, expected=expected):
                        with tempfile.TemporaryDirectory(dir=root) as request:
                            code, raw = execute(route, encode(data), Path(request))
                        self.assertEqual(code, expected)
                        if expected == 422:
                            self.assertIn("公司标志", decode(raw)["error"]["message"])
                            self.assertNotIn(str(root), decode(raw)["error"]["message"])
