# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""工程内可重复的隔离测试运行器。

不修改系统权限或业务源码：
- 将 TEMP/TMP/TMPDIR 隔离到 .phase1-cache/tmp-runs/<run_id>，避免污染工程根目录；
- 将 XDG_CACHE_HOME 指向 .phase1-cache/xdg；
- 通过真实脚本文件运行 unittest，避免 Windows multiprocessing(spawn) 的 <stdin> OSError；
- 默认原生模式不做任何 monkeypatch；在受限 SID 沙箱导致 os.mkdir(..., 0o700) 访问受限时，
  可显式传 --inherit-acl 开启诊断模式，并通过 PYTHONPATH 中的 sitecustomize.py 同步覆盖
  父进程与 spawn 子进程（日志中会明确标记，不冒充原生回归）。
"""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

DEFAULT_MODULES = [
    "tests.test_parser",
    "tests.test_export",
    "tests.test_cabinet",
    "tests.test_api",
    "tests.test_mcp",
    "tests.test_trial_fit",
    "tests.test_phase1_documents_compat",
    "tests.test_phase1_contracts_compat",
    "tests.test_run_isolated",
    "tests.test_phase1_conversion",
    "tests.test_phase1_assemblies",
    "tests.test_phase1_reference",
    "tests.test_phase1_http",
    "tests.test_phase1_interfaces",
]

SITECUSTOMIZE_CODE = """\
import os
import tempfile


class _InheritAclOS:
    def __getattr__(self, name):
        return getattr(os, name)

    def mkdir(self, path, mode=0o777):
        return os.mkdir(path)


tempfile._os = _InheritAclOS()
"""


def _windows_restricted_token() -> tuple[bool, str]:
    """只读检测当前 Windows 进程令牌是否为受限令牌（含限制 SID）。

    在受限令牌环境中，Python 3.13 的 os.mkdir(..., 0o700) 会写入剥离继承 ACE 的
    受保护 DACL，不仅写入失败还会遗留不可删的空探测目录；因此只读识别后直接跳过建目录。
    """
    if os.name != "nt":
        return False, ""
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.IsTokenRestricted.argtypes = [wintypes.HANDLE]
        advapi32.IsTokenRestricted.restype = wintypes.BOOL

        token = wintypes.HANDLE()
        token_query = 0x0008
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), token_query, ctypes.byref(token)):
            return False, ""
        try:
            if advapi32.IsTokenRestricted(token):
                return True, "restricted Windows token detected; skipped 0o700 mkdir to avoid residue"
        finally:
            kernel32.CloseHandle(token)
    except (AttributeError, OSError, ValueError):
        return False, ""
    return False, ""


def _cleanup_tree(root: Path) -> None:
    # 让标准库处理符号链接和 Windows 联接点。枚举失败只尝试移除该空目录。
    def remove_empty(function, path, _error):
        if function is os.scandir:
            try:
                os.rmdir(path)
            except OSError:
                pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(root, onexc=remove_empty)
    else:
        shutil.rmtree(root, onerror=remove_empty)


def probe_mkdir_0o700(base_dir: Path) -> tuple[bool, str]:
    restricted, reason = _windows_restricted_token()
    if restricted:
        return False, reason

    probe_dir = base_dir / f"probe-{uuid.uuid4().hex[:8]}"
    marker = probe_dir / "check.txt"
    created = False
    ok = False
    detail = ""
    try:
        os.mkdir(probe_dir, 0o700)
        created = True
        marker.write_text("ok", encoding="ascii")
        if marker.read_text(encoding="ascii") != "ok":
            detail = "readback mismatch"
        else:
            marker.unlink()
            probe_dir.rmdir()
            created = False
            ok = True
            detail = "ok"
    except OSError as exc:
        detail = f"{type(exc).__name__}: {exc}"
    finally:
        if created:
            try:
                marker.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                probe_dir.rmdir()
            except FileNotFoundError:
                pass
            except OSError as cleanup_exc:
                detail = f"{detail}; probe cleanup failed: {type(cleanup_exc).__name__}: {cleanup_exc}"
    return ok, detail


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="在工程内隔离临时目录与缓存并运行 unittest。")
    parser.add_argument(
        "targets",
        nargs="*",
        help="要运行的 unittest 模块或用例路径（默认运行第一阶段基线、试拼、兼容性及运行器测试）。",
    )
    parser.add_argument(
        "--inherit-acl",
        action="store_true",
        help="诊断模式：通过子进程继承的 sitecustomize.py 让 tempfile 目录继承父目录 ACL（不可替代原生回归）。",
    )
    parser.add_argument(
        "--probe-0o700",
        action="store_true",
        help="强制执行 os.mkdir(..., 0o700) 探测（诊断模式默认跳过以避免受限环境遗留探测目录）。",
    )
    parser.add_argument(
        "--skip-probe",
        action="store_true",
        help="显式跳过 os.mkdir(..., 0o700) 探测。",
    )
    parser.add_argument(
        "--target-root",
        type=Path,
        default=None,
        help="可选：将指定源码副本目录作为测试工作目录（用于重构前/后对照验证）。",
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="保留本次隔离临时目录用于排障。",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="传递 -v 给 unittest。")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    work_root = args.target_root.resolve() if args.target_root else repo_root
    cache_root = repo_root / ".phase1-cache"
    runs_root = cache_root / "tmp-runs"
    xdg_root = cache_root / "xdg"
    runs_root.mkdir(parents=True, exist_ok=True)
    xdg_root.mkdir(parents=True, exist_ok=True)

    run_id = f"run-{uuid.uuid4().hex[:10]}"
    run_root = runs_root / run_id
    run_tmp = run_root / "tmp"
    run_tmp.mkdir(parents=True, exist_ok=True)

    mode = "DIAGNOSTIC_INHERIT_ACL" if args.inherit_acl else "NATIVE"
    if args.skip_probe:
        probe_state = "SKIPPED (--skip-probe)"
        probe_ok: bool | None = None
    elif args.inherit_acl and not args.probe_0o700:
        probe_state = "SKIPPED (diagnostic mode skips 0o700 mkdir to avoid residue)"
        probe_ok = None
    else:
        probe_ok, probe_detail = probe_mkdir_0o700(run_root)
        probe_state = f"{probe_ok} ({probe_detail})"

    print(f"[run_isolated] mode={mode} native_0o700_probe={probe_state}")
    print(f"[run_isolated] work_root={work_root.name} tmp_run={run_id}")
    if args.inherit_acl:
        print("[run_isolated] NOTE: 当前为诊断模式（--inherit-acl），不替代原生回归结果。")
    elif probe_ok is False:
        print(
            "[run_isolated] WARNING: 原生 os.mkdir(..., 0o700) 探测失败，原生测试可能报 WinError 5；"
            "如需在受限环境做诊断，请显式传 --inherit-acl。"
        )

    before_root_tmps = {p.name for p in repo_root.glob("tmp*") if p.is_dir()}

    env = os.environ.copy()
    for key in ("TEMP", "TMP", "TMPDIR"):
        env[key] = str(run_tmp)
    env["XDG_CACHE_HOME"] = str(xdg_root)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    # 嵌套调用时排除上层运行器的诊断补丁，确保 NATIVE 子进程不会继承 sitecustomize。
    inherited_site = env.pop("DXF_TEST_DIAGNOSTIC_SITE", None)
    pythonpath_parts = [str(work_root)]
    if args.inherit_acl:
        site_dir = run_root / "site"
        site_dir.mkdir(parents=True, exist_ok=True)
        (site_dir / "sitecustomize.py").write_text(SITECUSTOMIZE_CODE, encoding="utf-8")
        pythonpath_parts.insert(0, str(site_dir))
        env["DXF_TEST_DIAGNOSTIC_SITE"] = str(site_dir)
    if existing := env.get("PYTHONPATH"):
        pythonpath_parts.extend(p for p in existing.split(os.pathsep) if p != inherited_site)
    env["PYTHONPATH"] = os.pathsep.join(pythonpath_parts)

    targets = args.targets or DEFAULT_MODULES
    cmd = [sys.executable, "-B", "-m", "unittest"]
    if args.verbose:
        cmd.append("-v")
    cmd.extend(targets)

    exit_code = 1
    try:
        completed = subprocess.run(cmd, cwd=work_root, env=env, check=False)
        exit_code = completed.returncode
    finally:
        after_root_tmps = {p.name for p in repo_root.glob("tmp*") if p.is_dir()}
        leaked_root = sorted(after_root_tmps - before_root_tmps)
        leftover_in_run = [p.name for p in run_tmp.iterdir()] if run_tmp.exists() else []
        if leaked_root:
            print(f"[run_isolated] ERROR: 工程根目录新增残留 tmp* 目录: {leaked_root}")
        if leftover_in_run:
            print(f"[run_isolated] NOTE: 本次隔离 tmp 内残留条目: {leftover_in_run}")
        if not args.keep_temp:
            _cleanup_tree(run_root)
            if run_root.exists():
                print(f"[run_isolated] WARNING: 隔离目录未能完全删除: {run_root.name}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
