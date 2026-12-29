# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""项目参数到 desktop_models.Project 的转换；标志图片落盘由入口显式注入。"""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path

from desktop_models import Project
from drawing.scans.types import ScanSettings

from .codec import Invalid, check, flag, numeric, string


def project_from(data, folder: Path | None = None, *, save_logo=None):
    allowed = {f.name for f in fields(Project)} - {"save_csv"}
    check(data, allowed, name="project")
    opts = {"save_csv": False}
    for key, value in data.items():
        if key in {"layouts", "frame_layers", "part_layers"}:
            if not isinstance(value, list) or len(value) > 100:
                raise Invalid(f"{key} 应为最多 100 项的名称数组。")
            opts[key] = tuple(string(s, key, 200) for s in value)
        elif key == "prices":
            if not isinstance(value, dict) or not all(numeric(v) for v in value.values()):
                raise Invalid("prices 应为单位与数字组成的对象。")
            opts[key] = value
        elif key == "sheet_size":
            if not isinstance(value, list) or len(value) != 2 or not all(numeric(v) for v in value):
                raise Invalid("sheet_size 应为长宽两个数字的数组。")
            opts[key] = tuple(value)
        elif key == "scan":
            check(value, {f.name for f in fields(ScanSettings)}, name="scan")
            for k, v in value.items():
                if k == "rotation":
                    string(v, k, 5)
                elif k in ("tile", "pdf_text"):
                    flag(value, k)
                elif k == "threshold":
                    if not numeric(v):
                        raise Invalid("threshold 应为 0 至 1 之间的数字。")
                elif (k != "last" or v is not None) and type(v) is not int:
                    raise Invalid(f"{k} 应为整数。")
            opts[key] = ScanSettings(**value)
        elif key == "logo":
            if save_logo is None or folder is None:
                raise Invalid("标志图片需通过本机上传接口提交。")
            opts[key] = str(save_logo(folder, value))
        else:
            opts[key] = string(value, "project." + key, 1000 if key == "note" else 200)
    project = Project(**opts)
    project.validate()
    return project
