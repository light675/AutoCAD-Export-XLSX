# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本地输出文件的通用发布逻辑。临时文件和目标文件在同一磁盘。"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path


def publish_copy(target: Path, writer: Callable[[Path], None]) -> Path:
    """完整写入后生成不冲突的新文件。避免同名输出和并发导出覆盖原文件。"""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".drawing-write-") as temp:
        staged = Path(temp) / target.name
        writer(staged)
        if not staged.is_file() or not staged.stat().st_size:
            raise OSError("写入结果为空，请检查输出目录。")
        for n in range(1, 10001):
            candidate = target if n == 1 else target.with_name(f"{target.stem}_{n}{target.suffix}")
            try:
                if os.name == "nt":
                    staged.rename(candidate)
                else:
                    try:
                        os.link(staged, candidate)
                    except FileExistsError:
                        raise
                    except OSError:
                        # 文件系统不支持硬链接时用排他性创建。
                        with staged.open("rb") as src, candidate.open("xb") as output:
                            try:
                                shutil.copyfileobj(src, output)
                            except OSError:
                                candidate.unlink(missing_ok=True)
                                raise
                return candidate
            except FileExistsError:
                continue
    raise FileExistsError("目录下同名文件太多，请更换输出名称或位置。")
