# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""演练验证脚本本身。仅使用本机回环与生成的响应，禁止发起外部调用。"""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from drawing.ai_transport import Config
from drawing.assistant.model import DEEPSEEK_MODEL, DEEPSEEK_URL
from tests import verify_designer as trial
from tests.test_design_session import NOTES, response


class Trial(unittest.TestCase):
    def test_no_live_call_without_key_and_consent(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch.object(trial, "run_design") as invoke,
            redirect_stderr(io.StringIO()),
        ):
            for args in (
                ["--live"],
                ["--consent"],
                ["--vision"],
                ["--live", "--consent"],
                ["--loopback", "--live", "--consent"],
                ["--loopback", "--consent"],
                ["--prompt-key"],
                ["--loopback", "--prompt-key"],
                ["--live", "--prompt-key"],
            ):
                with self.subTest(args=args), self.assertRaises(SystemExit) as failure:
                    trial.main(args)
                self.assertEqual(failure.exception.code, 2)
            with self.assertRaisesRegex(ValueError, "授权"):
                trial.check(None, Config(DEEPSEEK_URL, DEEPSEEK_MODEL, "fixture"))
            with self.assertRaisesRegex(ValueError, "仅允许"):
                trial.check(None, Config("https://example.invalid", DEEPSEEK_MODEL), consent=True)
            invoke.assert_not_called()

    def test_prompt_requires_hidden_console_and_never_falls_back(self):
        args = ["--live", "--consent", "--prompt-key"]
        buf = io.StringIO()
        with (
            patch.dict(os.environ, {"DEEPSEEK_API_KEY": "unused-fixture"}),
            patch.object(trial.sys, "stdin") as console,
            patch.object(trial.getpass, "getpass") as prompt,
            patch.object(trial, "check") as invoke,
            redirect_stdout(buf),
            redirect_stderr(buf),
        ):
            console.isatty.return_value = False
            with self.assertRaises(SystemExit):
                trial.main(args)
            prompt.assert_not_called()
            console.isatty.return_value = True
            for reason in (EOFError, KeyboardInterrupt, OSError, trial.getpass.GetPassWarning):
                prompt.side_effect = reason
                with self.subTest(reason=reason), self.assertRaises(SystemExit):
                    trial.main(args)
            prompt.side_effect = None
            for invalid in ("", "invalid fixture"):
                prompt.return_value = invalid
                with self.subTest(invalid=invalid), self.assertRaises(SystemExit):
                    trial.main(args)
            invoke.assert_not_called()
            self.assertNotIn("invalid fixture", buf.getvalue())
            self.assertNotIn("unused-fixture", buf.getvalue())

    def test_prompted_key_stays_in_process_and_out_of_report(self):
        buf = io.StringIO()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {}, clear=True),
            patch.object(trial, "__file__", str(Path(tmp) / "tests" / "verify_designer.py")),
            patch.object(trial.sys, "stdin") as console,
            patch.object(trial.getpass, "getpass", return_value="single-use-fixture"),
            patch.object(trial, "check", return_value={"verified": False}) as invoke,
            redirect_stdout(buf),
            redirect_stderr(buf),
        ):
            console.isatty.return_value = True
            self.assertEqual(trial.main(["--live", "--consent", "--prompt-key", "--vision"]), 1)
            invoke.assert_called_once()
            _, config, vision = invoke.call_args.args
            self.assertTrue(vision and invoke.call_args.kwargs["consent"])
            self.assertEqual(config.api_key, "single-use-fixture")
            self.assertEqual(config.endpoint(), DEEPSEEK_URL)
            self.assertNotIn("DEEPSEEK_API_KEY", os.environ)
            (report,) = Path(tmp).glob(".phase1-cache/designer-*/result.json")
            self.assertIn("两张缩略图", buf.getvalue())
            self.assertNotIn("single-use-fixture", buf.getvalue() + report.read_text("utf8") + repr(config))

    def test_three_local_modes(self):
        for options, mode, images in (
            ([], "offline", []),
            (["--loopback"], "loopback", [0, 0, 0]),
            (["--loopback", "--vision"], "loopback", [1, 0, 1]),
        ):
            with self.subTest(options=options), tempfile.TemporaryDirectory() as tmp:
                script = Path(tmp) / "tests" / "verify_designer.py"
                buf = io.StringIO()
                with patch.object(trial, "__file__", str(script)), redirect_stdout(buf):
                    self.assertEqual(trial.main(options), 0)
                (report,) = Path(tmp).glob(".phase1-cache/designer-*/result.json")
                saved = json.loads(report.read_text(encoding="utf8"))
                self.assertTrue(saved["flow_passed"])
                self.assertEqual(saved["mode"], mode)
                self.assertIsNone(saved["provider_billing"])
                self.assertEqual([r["images"] for r in saved["requests"]], images)
                self.assertNotIn("base64,", buf.getvalue())
                self.assertTrue(saved["input_unchanged"])
                self.assertFalse(list(Path(tmp).rglob("*.dwg")))
                if images:
                    self.assertFalse(trial.passed(dict(saved, mode="deepseek")))
                    self.assertFalse(trial.passed(dict(saved, independent_opinion="hold")))
                    self.assertFalse(trial.passed(dict(saved, images=not saved["images"])))

    def test_protocol_requires_model_usage_and_review(self):
        replies = []
        for name, params in (
            ("preview_design_sources", {"items": [], "appearance": "测试"}),
            ("draw_design_sample", {}),
            ("record_review", NOTES),
        ):
            obj = json.loads(response(name, params))
            obj.update(model=DEEPSEEK_MODEL, irrelevant="do-not-store")
            obj["usage"].update(prompt_cache_hit_tokens=20, prompt_cache_miss_tokens=50)
            replies.append(json.dumps(obj).encode())
        config = Config(DEEPSEEK_URL, DEEPSEEK_MODEL, "fixture-only")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(trial.model, "post_json", side_effect=replies) as stub,
        ):
            result = trial.check(Path(tmp), config, vision=True, consent=True)
            self.assertEqual(stub.await_count, 3)
            self.assertTrue(trial.passed(result))
            for field in ("model", "input_tokens", "output_tokens", "usage_responses"):
                changed = {**result["model"], field: 0}
                with self.subTest(field=field):
                    self.assertFalse(trial.passed(dict(result, model=changed)))
            for forbidden in ("do-not-store", "fixture-only", "base64,", "user_code"):
                self.assertNotIn(forbidden, str(result))
            calls = result["requests"]
            self.assertTrue(all(c["model_matches"] for c in calls))
            self.assertEqual([c["images"] for c in calls], [1, 0, 1])
            calls[-1]["images"] = 0
            self.assertFalse(trial.passed(result))
            calls[-1]["images"] = 1
            calls[-1].pop("usage")
            self.assertFalse(trial.passed(result))

    def test_receipts_never_copy_invalid_usage(self):
        for value in (-1, False, None, 20, "secret"):
            usage = {
                "prompt_tokens": 70,
                "completion_tokens": 12,
                "prompt_cache_hit_tokens": 20,
                "prompt_cache_miss_tokens": value,
            }
            data = json.dumps({"model": "unexpected", "usage": usage, "text": "private"})
            self.assertEqual(trial._receipt(data, DEEPSEEK_MODEL), {"model_matches": False})
        for payload in (b"not-json", b"[]", b"null"):
            self.assertEqual(trial._receipt(payload, DEEPSEEK_MODEL), {})
