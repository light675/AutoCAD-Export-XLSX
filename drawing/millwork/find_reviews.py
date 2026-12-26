# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用户主动查找时，只在已知成果目录中寻找整批意见。不会自动采用。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .evidence import Review, audit_id, checked_feedback, read_feedback
from .inspection import inspect_pair
from .workflow import DRAWING_DWG, DRAWING_DXF

FEEDBACK = "AI复核意见.json"
_SUFFIX = r"_[0-9]{8}_[0-9]{6}_[0-9a-f]{8}"
_LIMIT = 64


@dataclass(frozen=True)
class Candidate:
    path: Path
    review: Review

    @property
    def label(self):
        pending = sum(n.conclusion != "一致" for n in self.review.notes)
        title = self.path.parent.name.removeprefix("成品复核_")
        return f"{title}    {self.review.model}    /    待核 {pending} 个"


def _local(folder):
    """桌面查找不跟随链接、联接、重解析点或网络目录。"""
    from drawing.mcp.workspace import _ordinary

    folder = Path(folder).absolute()
    if str(folder).startswith(("\\\\", "//")) or folder == folder.parent:
        return False
    try:
        for p in (*reversed(folder.parents), folder):
            _ordinary(p, directory=True)
    except (OSError, ValueError):
        return False
    return True


def _recent(root, name):
    if not _local(root):
        return []
    try:
        entries = (p for p in root.iterdir() if re.fullmatch(name + _SUFFIX, p.name))
        return sorted(entries, key=lambda p: p.name, reverse=True)[:_LIMIT]
    except OSError:
        return []


def candidates(product, output, workspace=None):
    """只检查成品同级、输出目录及程序专用工作区，不递归搜索用户目录。"""
    from drawing.mcp.workspace import FOLDER, _ordinary

    roots = [Path(product).parent, Path(output)]
    if workspace is not None:
        roots.insert(0, Path(workspace) / FOLDER)
    roots.extend(p / FOLDER for p in _recent(Path(output), "AI图纸复核"))
    unique = set()
    for root in dict.fromkeys(roots):
        for folder in _recent(root, "成品复核"):
            if not _local(folder):
                continue
            path = folder / FEEDBACK
            if path in unique:
                continue
            try:
                _ordinary(path)
            except (OSError, ValueError):
                continue
            unique.add(path)
            yield path
            if len(unique) == _LIMIT:
                return


def find_reviews(product, output, workspace=None):
    """先复测两份实际图纸。筛去错版、未完成或损坏的结果，合并重复导入的相同意见。"""
    product = Path(product)
    paths = list(candidates(product, output, workspace))
    if not paths:
        return None, ()
    audit = inspect_pair(product / DRAWING_DXF, product / DRAWING_DWG)
    identifier = audit_id(audit)
    matches = {}
    for path in sorted(paths, key=lambda p: p.parent.name, reverse=True):
        try:
            data = read_feedback(path)
            if data.get("audit_id") != identifier:
                continue
            opinion = checked_feedback(audit, data)
        except (ValueError, OSError, RecursionError):
            continue
        matches.setdefault(opinion, Candidate(path, opinion))
    return audit, tuple(matches.values())
