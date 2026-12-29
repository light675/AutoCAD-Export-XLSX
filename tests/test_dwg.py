# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""DWG 只读副本、固定脚本与接口显式启用。常规测试不需要商业 CAD 软件。"""

from __future__ import annotations

import base64
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from desktop_models import source_paths
from drawing import dwg
from drawing.api import analyze
from drawing.api.schema import Invalid, save_file
from export_cli import find_files


@contextmanager
def _windows_lock(directory):
    """给测试自己创建的目录保留一个不能共享删除的 Windows 句柄。"""
    import ctypes as ct
    from ctypes import wintypes as win

    system = ct.WinDLL("kernel32", use_last_error=True)
    open_dir = system.CreateFileW
    open_dir.argtypes = [win.LPCWSTR, win.DWORD, win.DWORD, win.LPVOID, win.DWORD, win.DWORD, win.HANDLE]
    open_dir.restype = win.HANDLE
    system.CloseHandle.argtypes = [win.HANDLE]
    handle = open_dir(str(directory), 0x80000000, 3, None, 3, 0x02000000, None)
    if handle == win.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        yield
    finally:
        system.CloseHandle(handle)


@unittest.skipUnless(os.name == "nt", "需要 Windows 目录句柄")
class CadProfileCleanup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lock = self.root / "profile" / "Temp"
        self.lock.mkdir(parents=True)
        (self.root / "model.dxf").write_bytes(b"fixture")
        (self.root / "profile" / "test.log").write_bytes(b"log")

    def test_only_locked_empty_profile_remains_and_drawing_is_removed(self):
        from drawing.process import _finish_cad_work

        with _windows_lock(self.lock):
            _finish_cad_work(self.temp)
            self.assertEqual(set(self.root.rglob("*")), {self.lock.parent, self.lock})

    def test_file_in_use_is_not_treated_as_empty_profile(self):
        from drawing.process import _finish_cad_work

        with (self.lock / "fixture.dwg").open("wb") as stream:
            stream.write(b"test")
            with self.assertRaises(PermissionError):
                _finish_cad_work(self.temp)

    def test_other_locked_folder_still_fails(self):
        from drawing.process import _finish_cad_work

        other = self.root / "other"
        other.mkdir()
        with _windows_lock(other), self.assertRaises(PermissionError):
            _finish_cad_work(self.temp)


class ReadDwg(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.source = self.base / "图纸 空格 & 规格.dwg"
        self.source.write_bytes(b"AC1024" + bytes(range(120)))
        self.tool = dwg.Converter(self.base / "accoreconsole.exe")
        tool = patch.object(dwg, "detect", return_value=self.tool)
        tool.start()
        self.addCleanup(tool.stop)

    def test_direct_and_folder_filter(self):
        (self.base / "ignore.csv").touch()
        self.assertEqual(source_paths([self.base, self.source]), ([self.source], []))
        self.assertEqual(find_files(self.base, "all"), [self.source])
        self.assertEqual(find_files(self.base, "xlsx"), [])

    def success(self, args, cwd, timeout):
        from drawing.pipeline import sample_drawing

        self.assertIn("/readonly", args)
        self.assertIn("/isolate", args)
        input_file = args[args.index("/i") + 1]
        self.assertEqual(input_file.read_bytes(), self.source.read_bytes())
        self.assertEqual(input_file.parent.parent, cwd)
        self.assertNotIn(self.source, args)
        self.assertNotIn(self.source.name, args[args.index("/s") + 1].read_text())
        self.assertEqual(args[args.index("/s") + 1].read_bytes(), b"_.DXFOUT\r\nresult.dxf\r\n16\r\n")
        sample_drawing(cwd / "result.dxf")
        return 0

    def test_read_pipeline_preserves_original_and_cleans_copy(self):
        before = self.source.read_bytes()
        with patch.object(dwg, "run_hidden", side_effect=self.success) as run:
            with dwg.copy_as_dxf(self.source) as (out, name):
                self.assertTrue(out.is_file())
                self.assertEqual(name, "AutoCAD Core Console")
            self.assertFalse(out.parent.exists())
            data = analyze(self.source)
            self.assertEqual(run.call_count, 2)
            self.assertEqual(len(data["rows"]), 8)
            self.assertIn("只读转换", str(data["issues"]))
        self.assertEqual(self.source.read_bytes(), before)

    def test_unavailable_or_damaged_input(self):
        with patch.object(dwg, "run_hidden", return_value=1):
            with self.assertRaisesRegex(ValueError, "未输出"):
                analyze(self.source)
        with patch.object(dwg, "detect", return_value=None):
            with self.assertRaisesRegex(ValueError, "需要本机"):
                analyze(self.source)
        self.source.write_bytes(b"acad.txt")
        with patch.object(dwg, "run_hidden") as run:
            with self.assertRaisesRegex(ValueError, "文件头无效"):
                analyze(self.source)
            run.assert_not_called()

    def test_replaced_during_conversion(self):
        def changed(*args, **kwargs):
            self.success(*args, **kwargs)
            self.source.write_bytes(b"AC1024-replaced")
            return 0

        with patch.object(dwg, "run_hidden", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "期间原 DWG"):
                analyze(self.source)

    def test_oda_has_single_input_and_uses_temporary_output(self):
        def convert(args, cwd, timeout):
            self.assertEqual(args[3:], ["ACAD2018", "DXF", "0", "0", "*.dwg"])
            self.assertEqual([p.name for p in args[1].iterdir()], ["model.dwg"])
            self.assertTrue(args[2].is_relative_to(cwd))
            (args[2] / "model.dxf").write_bytes(b"0\nSECTION\n" + b" " * 80)
            return 0

        with (
            patch.object(dwg, "detect", return_value=dwg.Converter(self.base / "ODAFileConverter.exe")),
            patch.object(dwg, "run_hidden", side_effect=convert),
        ):
            with dwg.copy_as_dxf(self.source) as (out, name):
                self.assertEqual(name, "ODA File Converter")
                self.assertTrue(out.is_file())

    def test_api_explicit_enable(self):
        data = {"filename": "test.dwg", "data": base64.b64encode(self.source.read_bytes()).decode("ascii")}
        with patch.dict(os.environ, CAD_EXPORT_API_DWG="0"):
            with self.assertRaisesRegex(Invalid, "未启用 DWG"):
                save_file(self.base, data)
        with patch.dict(os.environ, CAD_EXPORT_API_DWG="1"):
            self.assertEqual(save_file(self.base, data).read_bytes(), self.source.read_bytes())
