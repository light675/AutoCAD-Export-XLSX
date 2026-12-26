# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""离线推理组件不会在自动化测试中联网或下载模型。"""

from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from drawing.api.protocol import dispatch, health
from drawing.naming.offline import LocalModel, _command, _instruction, _parse, choices
from drawing.naming.offline_assets import Cancelled, Resource, _SecureRedirects, prepare, verify
from drawing.naming.provider import ProviderError, safe_rows
from drawing.naming.types import Item


def sample(hint, index=2):
    return safe_rows([Item(f"S1R{index}", "CSV", index, 1, sizes=(1600, 510, 18), notes=hint)])[0]


class LocalNaming(unittest.TestCase):
    def test_conflicting_and_dimension_only_input(self):
        self.assertFalse(choices(sample("产品标记 白色 长方形")))
        self.assertFalse(choices(sample("层板或侧板")))
        self.assertFalse(choices(sample("左侧板与右侧板")))
        self.assertEqual(choices(sample("活动层板")), ["活动层板"])
        self.assertEqual(choices(sample("铰链 拉手")), ["门板"])
        self.assertIn("抽屉侧板", choices(sample("导轨")))
        self.assertFalse(choices(sample("导轨 铰链")))

    def test_schema_and_data_are_per_row(self):
        rows = [sample("左侧板 绝不能写入推理请求的客户名"), sample("右侧板封边", 3)]
        prompt, schema = _instruction(rows)
        self.assertNotIn("客户名", prompt)
        self.assertEqual(schema["properties"]["S1R2"]["enum"], ["左侧板", "待核"])
        self.assertEqual(schema["required"], ["S1R2", "S1R3"])
        result = _parse('{"S1R2":"左侧板","S1R3":"待核"} [end of text]\n'.encode(), rows)
        self.assertEqual(list(result), ["S1R2"])
        self.assertFalse(result["S1R2"].reliable)
        for response in (
            '{"S1R2":"左侧板"}',
            '{"S1R3":"右侧板","S1R2":"右侧板"}',
            '{"S1R2":"左侧板","S1R3":"右侧板","S1R2":"左侧板"}',
            '{"S1R2":"=ABC","S1R3":"右侧板"}',
            '{"S1R2":"左侧板","S1R3":"右侧板","S1R5":"开槽"}',
        ):
            with self.subTest(response=response), self.assertRaises(ProviderError):
                _parse(response.encode(), rows)

    def test_local_command_has_no_service_or_user_text(self):
        path = Path("sample")
        args = _command(path / "llama-completion.exe", path / "model.gguf", path)
        self.assertIn("--offline", args)
        self.assertIn("--single-turn", args)
        self.assertFalse({"--host", "--api-key", "--port", "--prompt", "--interactive"} & set(args))
        self.assertFalse(any(v.startswith(("https://", "http://")) for v in args))

    def test_server_controls_offline_mode_and_requires_consent(self):
        model = LocalModel(Path("demo"))
        self.assertEqual(health(model)["ai_mode"], "offline")
        self.assertEqual(health()["ai_mode"], "disabled")
        with patch("drawing.naming.offline.infer") as mock:
            mock.return_value = {}
            base = {"rows": [sample("顶板")], "consent": True}
            for extra in ({"consent": False}, {"folder": "alter"}, {"model": "url"}):
                with self.assertRaises(ValueError):
                    dispatch("/v1/names/suggest", base | extra, Path("."), model)
            mock.assert_not_called()
            out = dispatch("/v1/names/suggest", base, Path("."), model)
            self.assertEqual(out["unresolved"], ["S1R2"])
            self.assertEqual(mock.call_args.args, (model.folder, base["rows"]))


class LocalAssetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.payload = b"dummy-model"
        self.asset = Resource(
            "test.bin",
            "https://example.invalid/resource",
            len(self.payload),
            hashlib.sha256(self.payload).hexdigest(),
        )
        self.path = self.root / self.asset.name

    def test_matching_bytes_skip_network_and_corruption_never_overwrites(self):
        with (
            patch("drawing.naming.offline_assets.RESOURCES", (self.asset,)),
            patch("drawing.naming.offline_assets.build_opener") as net,
        ):
            net.return_value.open.return_value = io.BytesIO(self.payload)
            prepare(self.root, lambda *_: None, lambda: False)
            self.assertEqual(self.path.read_bytes(), self.payload)
            prepare(self.root, lambda *_: None, lambda: False)
            net.return_value.open.assert_called_once()
            self.path.write_bytes(b"x" * len(self.payload))
            with self.assertRaises(ProviderError):
                prepare(self.root, lambda *_: None, lambda: False)
            self.assertEqual(self.path.read_bytes(), b"x" * len(self.payload))
            net.return_value.open.assert_called_once()

    def test_partial_download_is_discarded(self):
        with (
            patch("drawing.naming.offline_assets.RESOURCES", (self.asset,)),
            patch("drawing.naming.offline_assets.build_opener") as net,
        ):
            net.return_value.open.return_value = io.BytesIO(b"partial")
            with self.assertRaises(ProviderError):
                prepare(self.root, lambda *_: None, lambda: False)
            self.assertFalse(list(self.root.iterdir()))
            with self.assertRaises(Cancelled):
                prepare(self.root, lambda *_: None, lambda: True)
            self.path.write_bytes(self.payload)
            with self.assertRaises(Cancelled):
                verify(self.root, self.asset, lambda *_: None, lambda: True)

    def test_downgrade_redirect_is_rejected(self):
        with self.assertRaises(ProviderError):
            _SecureRedirects().redirect_request(None, None, 302, None, {}, "http://example.invalid/resource")
