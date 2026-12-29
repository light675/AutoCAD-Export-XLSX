# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""DWG 交付和独立测量，只能执行内置固定作业，不读取用户脚本或连接活动文档。"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from drawing.dwg import _READ_SCRIPT, detect
from drawing.files import publish_copy
from drawing.process import cad_workspace, run_hidden
from dxf_reader import read_dxf_safely

from .projection import Element, read_views
from .solids import Model, read_solids

_SAVE = "_.SAVEAS\n_2018\nwhole.dwg"
# 原生测量只读矩形与身份文字。尺寸公式所在的 AX-PART 层不在选择集内。
_OBSERVE = r"""(setq ax-f (open "inspection.tsv" "w" "utf8"))
(defun ax-num (v) (rtos v 2 8))
(defun ax-pair (p) (strcat (ax-num (car p)) "|" (ax-num (cadr p))))
(defun ax-line (v) (write-line v ax-f))
(defun ax-get (k) (cdr (assoc k ax-data)))
(defun ax-clean (s) (vl-string-translate (strcat (chr 13) (chr 10) "|") "   " s))
(ax-line (strcat "U|" (itoa (getvar "INSUNITS"))))
(setq ax-s (ssget "_X" '((410 . "Model") (8 . "AX-CUT,AX-ID"))))
(setq ax-n 0)
(defun ax-prop (p) (if (= 10 (car p)) (ax-line (strcat "P|" (ax-pair (cdr p)))) (if (and (= 42 (car p)) (/= 0 (cdr p))) (ax-line "ARC"))))
(defun ax-shape () (ax-line (strcat "B|" (ax-get 8) "|" (ax-get 5) "|" (itoa (ax-get 70)) "|" (ax-num (cond ((ax-get 39)) (T 0))))) (foreach p ax-data (ax-prop p)))
(defun ax-text () (ax-line (strcat "T|" (ax-get 8) "|" (ax-get 5) "|" (ax-pair (ax-get 10)) "|" (ax-clean (ax-get 1)))))
(defun ax-emit () (if (and (ax-get 210) (not (equal (ax-get 210) '(0.0 0.0 1.0) 0.000001))) (ax-line "PLANE")))
(defun ax-read () (setq ax-data (entget (ssname ax-s ax-n))) (setq ax-n (1+ ax-n)) (ax-emit) (if (= "LWPOLYLINE" (ax-get 0)) (ax-shape) (if (= "TEXT" (ax-get 0)) (ax-text) (ax-line "OTHER"))))
(if ax-s (repeat (sslength ax-s) (ax-read)))
(ax-line (strcat "END|" (itoa ax-n)))
(close ax-f)"""


def ready():
    tool = detect()
    return bool(tool and tool.program.name.lower() == "accoreconsole.exe")


def _run(source, folder, *, record, assembly=False):
    tool = detect()
    if not tool or tool.program.name.lower() != "accoreconsole.exe":
        raise ValueError("DWG 生成与原生测量需要本机安装并完成授权的 AutoCAD Core Console。")
    script = folder / "job.scr"
    script.write_bytes(
        ((_OBSERVE if record else _SAVE).strip().replace("\n", "\r\n") + "\r\n").encode("ascii")
        + (_READ_SCRIPT if assembly else b"")
    )
    copy = folder / ("model.dwg" if record else "model.dxf")
    shutil.copyfile(source, copy)
    profile = folder / "profile"
    profile.mkdir()
    args = [
        tool.program,
        "/i",
        copy,
        "/s",
        script,
        "/readonly",
        "/isolate",
        "CadExport" + folder.name[-8:],
        profile,
    ]
    try:
        code = run_hidden(args, folder, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("AutoCAD 独立作业未完成。请检查本机安装与授权。") from exc
    file = folder / ("inspection.tsv" if record else "whole.dwg")
    if code:
        raise ValueError(
            "AutoCAD 独立作业未正常退出。请检查本机授权、Windows「文档」目录和隔离配置的读写权限。"
        )
    if not file.is_file() or file.is_symlink() or not file.stat().st_size:
        raise ValueError("AutoCAD 未返回测量数据。" if record else "AutoCAD 未生成可读的 DWG。")
    return file


def create_dwg(source: Path, destination: Path) -> Path:
    """仅用于应用按已核对需求生成的 DXF，已存在的目标文件不会被覆盖。"""
    if source.suffix.lower() != ".dxf" or destination.suffix.lower() != ".dwg":
        raise ValueError("交付文件格式不正确。")
    with cad_workspace("cad-new-") as temp:
        data = _run(source, temp, record=False)
        with data.open("rb") as stream:
            if stream.read(6) != b"AC1032":
                raise ValueError("保存结果不是 DWG 2018 格式，请核对 AutoCAD 版本。")
        return publish_copy(destination, lambda out: shutil.copyfile(data, out))


@dataclass(frozen=True)
class Capture:
    contours: str
    model: Model
    views: dict[str, Element] | None = None


def observations(source: Path, *, assembly=False) -> str | Capture:
    """重新打开成品，不复用创建进程、需求对象或来自 DXF 的尺寸。"""
    if source.suffix.lower() != ".dwg":
        raise ValueError("原生核验需要交付的 DWG 文件。")
    with source.open("rb") as file:
        if file.read(6) != b"AC1032":
            raise ValueError("请选择本软件生成的 DWG 2018 交付图。")
    with cad_workspace("cad-check-") as temp:
        result = _run(source, temp, record=True, assembly=assembly)
        if result.stat().st_size > 64 * 1024 * 1024:
            raise ValueError("测量结果过大，请按墙面分批生成。")
        lines = result.read_text(encoding="utf-8-sig")
        if not assembly:
            return lines
        saved = temp / "result.dxf"
        if not saved.is_file() or saved.is_symlink() or not 48 <= saved.stat().st_size <= 1024**3:
            raise ValueError("未能从 DWG 取得三维核验副本，无法确认装配实体。")
        doc, mode = read_dxf_safely(saved)
        model = read_solids(doc)
        if mode.endswith("recover"):
            model.errors.append("DWG 三维副本需要恢复，可能缺少实体。")
        return Capture(lines, model, read_views(doc))
