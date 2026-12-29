# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""柜体模型读取与核查。路径授权、上传和报告可见范围由调用入口处理。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from drawing.cabinet.checks import Options, Report, check_assembly
from drawing.cabinet.exchange import read_model
from drawing.cabinet.model import Assembly

MODEL_UNITS = ("mm", "cm", "m", "in")


def check_model(
    source: Path | Assembly,
    *,
    unit: str = "mm",
    options: Mapping[str, float | bool] | None = None,
) -> Report:
    """先读取文件或使用已构造的毫米模型，再校验选项，保留源文件错误的优先级。"""
    assembly = read_model(source, unit=unit) if isinstance(source, Path) else source
    return check_assembly(assembly, Options(**options) if options is not None else None)


def model_summary(report: Report) -> dict[str, int | bool]:
    """两种协议都可公开的统计，不包含图纸内容、路径或板件标识。"""
    return {
        "panels": len(report.assembly.panels),
        "inferred": report.assembly.inferred,
        "contacts": len(report.joints),
    }
