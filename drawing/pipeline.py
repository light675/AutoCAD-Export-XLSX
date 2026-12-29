# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""桌面、命令行服务和 Python 接口共用的出表入口。保留原导入路径与调用签名。"""

from __future__ import annotations

from pathlib import Path

from desktop_models import Project, Result
from drawing.conversion.output import ExportFolder
from drawing.conversion.reader import HandleWarnings, Parsed, parse
from drawing.conversion.workbook import write
from drawing.sample_plan import sample_drawing

__all__ = ["ExportFolder", "HandleWarnings", "Parsed", "export_to_stage", "parse", "sample_drawing", "write"]


def export_to_stage(
    source: Path | None, stage: Path, project: Project, progress=lambda _: None, *, with_locator=False
) -> Result:
    parsed = parse(source, project, stage, progress, with_locator=with_locator)
    return write(parsed, parsed.check(progress), stage, progress)
