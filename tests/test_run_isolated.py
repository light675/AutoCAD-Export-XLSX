# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""tests/run_isolated.py 权限探测防残留与原生/诊断模式区分回归测试。"""

from __future__ import annotations

import contextlib
import io
import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from tests import run_isolated

ROOT = Path(__file__).resolve().parent.parent


class RunIsolatedProbeTests(unittest.TestCase):
    def setUp(self):
        self.base = ROOT / ".phase1-cache" / "tmp-runs" / f"test-probe-{uuid.uuid4().hex}"
        self.base.mkdir(parents=True)
        self.addCleanup(self.base.rmdir)

    def _create_probe(self, path, mode):
        # 故障注入仅验证清理路径，强制模拟普通令牌时不得在限制令牌宿主创建真实 0700 目录。
        self.assertEqual(mode, 0o700)
        self.assertEqual(path.parent, self.base)
        path.mkdir()

    def test_probe_cleans_up_when_write_fails_after_mkdir(self):
        with (
            patch.object(run_isolated, "_windows_restricted_token", return_value=(False, "")),
            patch.object(run_isolated, "os", wraps=os) as probe_os,
            patch.object(Path, "write_text", side_effect=PermissionError(13, "Access is denied")),
        ):
            probe_os.mkdir.side_effect = self._create_probe
            ok, detail = run_isolated.probe_mkdir_0o700(self.base)
        self.assertFalse(ok)
        self.assertIn("PermissionError", detail)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_probe_cleans_up_on_readback_mismatch(self):
        with (
            patch.object(run_isolated, "_windows_restricted_token", return_value=(False, "")),
            patch.object(run_isolated, "os", wraps=os) as probe_os,
            patch.object(Path, "read_text", return_value="corrupted"),
        ):
            probe_os.mkdir.side_effect = self._create_probe
            ok, detail = run_isolated.probe_mkdir_0o700(self.base)
        self.assertFalse(ok)
        self.assertEqual(detail, "readback mismatch")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_probe_skips_mkdir_on_restricted_windows_token(self):
        with (
            patch.object(
                run_isolated,
                "_windows_restricted_token",
                return_value=(True, "restricted Windows token detected; skipped 0o700 mkdir to avoid residue"),
            ),
            patch.object(os, "mkdir", side_effect=AssertionError("受限令牌下不应调用 os.mkdir(..., 0o700)")),
        ):
            ok, detail = run_isolated.probe_mkdir_0o700(self.base)
        self.assertFalse(ok)
        self.assertIn("restricted Windows token", detail)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_native_child_drops_only_inherited_diagnostic_site(self):
        site = str(self.base / "site")
        other = str(self.base / "other")
        variables = {"DXF_TEST_DIAGNOSTIC_SITE": site, "PYTHONPATH": os.pathsep.join([site, other])}
        with (
            patch.dict(os.environ, variables),
            patch.object(run_isolated.subprocess, "run") as launch,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            launch.return_value.returncode = 0
            self.assertEqual(run_isolated.main(["--skip-probe", "tests.test_parser"]), 0)
        child_env = launch.call_args.kwargs["env"]
        self.assertNotIn("DXF_TEST_DIAGNOSTIC_SITE", child_env)
        self.assertEqual(child_env["PYTHONPATH"].split(os.pathsep), [str(ROOT), other])

    def test_diagnostic_mode_skips_probe_and_distinguishes_from_native(self):
        runs_root = ROOT / ".phase1-cache" / "tmp-runs"
        before_runs = {p.name for p in runs_root.iterdir()} if runs_root.exists() else set()

        diag_buf = io.StringIO()
        with (
            patch.object(
                run_isolated,
                "probe_mkdir_0o700",
                side_effect=AssertionError("诊断模式默认不应调用 0o700 建目录探测"),
            ),
            contextlib.redirect_stdout(diag_buf),
        ):
            diag_rc = run_isolated.main(["--inherit-acl", "tests.test_parser"])
        self.assertEqual(diag_rc, 0)
        diag_out = diag_buf.getvalue()
        self.assertIn("mode=DIAGNOSTIC_INHERIT_ACL", diag_out)
        self.assertIn("native_0o700_probe=SKIPPED", diag_out)
        self.assertIn("不替代原生回归", diag_out)

        native_buf = io.StringIO()
        with contextlib.redirect_stdout(native_buf):
            native_rc = run_isolated.main(["tests.test_parser"])
        self.assertEqual(native_rc, 0)
        native_out = native_buf.getvalue()
        self.assertIn("mode=NATIVE", native_out)
        self.assertNotIn("DIAGNOSTIC_INHERIT_ACL", native_out)

        after_runs = {p.name for p in runs_root.iterdir()} if runs_root.exists() else set()
        self.assertEqual(after_runs - before_runs, set())


if __name__ == "__main__":
    unittest.main()
