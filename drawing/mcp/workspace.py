# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""MCP 本机目录边界。只接收工作区一级文件名和本软件生成的作业编号。"""

from __future__ import annotations

import re
import stat
from dataclasses import dataclass
from pathlib import Path

from drawing.contracts.formats import RESERVED, SOURCE
from drawing.millwork.workflow import BRIEF, DRAWING_DWG, DRAWING_DXF, RECEIPT, SAMPLE_DWG, SAMPLE_DXF

FOLDER = "图纸出表成果"
BRIEFS = {".docx", ".json"}
JOB = re.compile(
    r"(需求草稿|局部试画|全屋出图|分批复核|成品复核|解析导出|名称补充|版本对照|结构检查|原板试排|绘图草案)_[0-9]{8}_[0-9]{6}_[0-9a-f]{8}"
)
INPUT_LIMIT = 512 * 1024 * 1024


def _link(path):
    return (
        path.is_symlink()
        or path.is_junction()
        or bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    )


def _ordinary(path, *, directory=False):
    if not path.exists() or _link(path):
        raise ValueError("找不到该文件或目录，不能使用链接和重解析点。")
    status = path.stat()
    if directory:
        if not stat.S_ISDIR(status.st_mode):
            raise ValueError("需要普通本机目录。")
    elif not stat.S_ISREG(status.st_mode) or status.st_nlink != 1 or not 0 < status.st_size <= INPUT_LIMIT:
        raise ValueError("仅支持非空、无硬链接且不超过 512 MiB 的普通文件。")
    return path


def _safe(name):
    return (
        isinstance(name, str)
        and 0 < len(name) <= 220
        and name == name.strip()
        and not name.endswith(".")
        and not name.startswith((".", "~$"))
        and not RESERVED.match(name)
        and not re.search(r'[\\/:*?"<>|\x00-\x1f\ud800-\udfff]', name)
    )


@dataclass(frozen=True)
class Workspace:
    root: Path
    allow_output: bool = False
    allow_dwg: bool = False
    share_details: bool = False

    def __post_init__(self):
        raw = Path(self.root).absolute()
        if str(raw).startswith(("\\\\", "//")):
            raise ValueError("工作区须为本机专用目录。")
        for item in (raw, *raw.parents):
            _ordinary(item, directory=True)
        root = raw.resolve(strict=True)
        if root == root.parent:
            raise ValueError("请选择专用工作区，不能开放整个磁盘。")
        object.__setattr__(self, "root", root)

    def check(self):
        for p in (self.root, *self.root.parents):
            _ordinary(p, directory=True)

    def dwg(self):
        if not self.allow_dwg:
            raise ValueError("此会话未授权 DWG 本机处理。")

    def source(self, name, suffixes=SOURCE):
        self.check()
        if not _safe(name) or Path(name).suffix.lower() not in suffixes:
            raise ValueError("请提供工作区第一层、受支持的单个文件名。")
        if Path(name).suffix.lower() == ".dwg":
            self.dwg()
        file = _ordinary(self.root / name)
        if file.resolve().parent != self.root:
            raise ValueError("文件超出工作区。")
        return file

    def outputs(self, *, create=False):
        self.check()
        path = self.root / FOLDER
        if create:
            if not self.allow_output:
                raise ValueError("此会话为只读模式，未授权输出文件。")
            path.mkdir(exist_ok=True)
        return _ordinary(path, directory=True)

    def job(self, job_id, allowed):
        m = JOB.fullmatch(job_id) if isinstance(job_id, str) else None
        if not m or m[1] not in allowed:
            raise ValueError("请提供符合当前步骤的作业编号。")
        return _ordinary(self.outputs() / job_id, directory=True)

    def files(self, offset=0, limit=60):
        self.check()
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("每页请取 1 至 100 个项目。")
        found = []
        for p in self.root.iterdir():
            if not _safe(p.name) or p.suffix.lower() not in SOURCE | BRIEFS:
                continue
            try:
                self.source(p.name, SOURCE | BRIEFS)
                found.append({"name": p.name, "bytes": p.stat().st_size})
            except (OSError, ValueError):
                continue
        jobs = []
        if (self.root / FOLDER).is_dir():
            for p in self.outputs().iterdir():
                if JOB.fullmatch(p.name) and p.is_dir() and not _link(p):
                    jobs.append(p.name)
        found.sort(key=lambda item: item["name"].casefold())
        return {
            "files": found[offset : offset + limit],
            "total": len(found),
            "offset": offset,
            "jobs": sorted(jobs, reverse=True)[offset : offset + limit],
            "job_count": len(jobs),
        }

    def brief(self, name):
        if JOB.fullmatch(name):
            folder = self.job(name, {"需求草稿", "局部试画", "全屋出图"})
            structured = _ordinary(folder / BRIEF)
            if name.startswith("需求草稿_"):
                from drawing.millwork.brief import read
                from drawing.millwork.form import load_form

                word = _ordinary(folder / "需求书.docx")
                if read(load_form(word)).digest != read(load_form(structured)).digest:
                    raise ValueError(
                        "草稿的 Word 和 JSON 已不一致。请将确认的版本复制到工作区第一层，按文件名重新检查和试画。"
                    )
            return structured
        return self.source(name, BRIEFS)

    def checkpoint(self, name):
        return _ordinary(self.job(name, {"分批复核"}) / "复核进度.json")

    def feedback(self, name):
        return _ordinary(self.job(name, {"成品复核"}) / "AI复核意见.json")

    def sample(self, name):
        folder = self.job(name, {"局部试画"})
        for key in (RECEIPT, BRIEF):
            _ordinary(folder / key)
        return folder

    def pair(self, job, dxf, dwg):
        self.dwg()
        if job:
            if dxf or dwg:
                raise ValueError("作业编号和文件对请二选一。")
            folder = self.job(job, {"全屋出图", "局部试画"})
            names = (DRAWING_DXF, DRAWING_DWG) if job.startswith("全屋出图") else (SAMPLE_DXF, SAMPLE_DWG)
            return tuple(_ordinary(folder / name) for name in names)
        return self.source(dxf, {".dxf"}), self.source(dwg, {".dwg"})


def configuration(workspace, *, write=False, dwg=False, details=False):
    """生成可粘贴的 MCP 客户端配置，不触碰其他应用配置和密钥。"""
    import sys

    from desktop_models import APP_TITLE

    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).with_name(APP_TITLE + "MCP.exe")
        server = {"command": str(exe), "args": ["--mcp"]}
    else:
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            exe = exe.with_name("python.exe")
        server = {
            "command": str(exe),
            "args": ["-m", "drawing.mcp"],
            "cwd": str(Path(__file__).resolve().parents[2]),
        }
    server["args"] += ["--workspace", str(Path(workspace).absolute())]
    for enabled, arg in ((write, "--allow-output"), (dwg, "--allow-dwg"), (details, "--share-details")):
        if enabled:
            server["args"].append(arg)
    return {"mcpServers": {"cad-export": server}}
