# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在目标磁盘上暂存导出目录，完整写入后另名提交。"""

from __future__ import annotations

import tempfile
from pathlib import Path

from desktop_models import Result
from drawing.files import unused


class ExportFolder:
    """仅管理本次新建的临时目录。多个实例同时导出也不会覆盖已完成的报价。"""

    def __init__(self, output: Path):
        output.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=output, prefix=".cad-work-", ignore_cleanup_errors=True)
        self.path = Path(self.temp.name)

    def finish(self, result: Result):
        if not (self.path / result.workbook).is_file():
            raise OSError("未找到已生成的工作簿。")
        target = self.path.parent / f"{Path(result.filename).stem}_导出"
        for _ in range(10):
            dest = unused(target, folder=True)
            try:
                self.path.rename(dest)
                result.folder = str(dest)
                return dest
            except FileExistsError:
                continue
        raise OSError("输出目录正在使用，请换一个文件夹。")

    def close(self):
        self.temp.cleanup()
