# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""桌面版与独立工作进程之间只传递数据，不传递窗口、文件句柄或 CAD 实体。"""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from drawing.scans.types import SCAN_SUFFIXES, ScanSettings

APP_TITLE = "图纸出表"
VERSION = "2.0.0"
DEMO_NAME = "样例 · 客厅柜.dxf"
PROFILE_FIELDS = ("company", "contact", "company_phone", "company_address", "logo")
PRICE_UNITS = ("平方", "米", "件", "套")


@dataclass
class Project:
    company: str = ""
    contact: str = ""
    company_phone: str = ""
    company_address: str = ""
    logo: str = ""
    customer: str = ""
    customer_phone: str = ""
    address: str = ""
    project: str = ""
    title: str = "全屋定制产品报价表"
    note: str = ""
    unit: str = "mm"
    worksheet: str = ""
    layouts: tuple[str, ...] = ()
    frame_layers: tuple[str, ...] = ()
    part_layers: tuple[str, ...] = ()
    save_csv: bool = True
    sheet_size: tuple[float, float] | None = None
    prices: dict[str, float] = field(default_factory=dict)
    scan: ScanSettings = field(default_factory=ScanSettings)

    def validate(self):
        self.scan.validate()
        if self.unit not in ("mm", "cm", "m", "in"):
            raise ValueError("图纸坐标单位无效。")
        if self.sheet_size is not None:
            if len(self.sheet_size) != 2 or any(not math.isfinite(n) or n <= 0 for n in self.sheet_size):
                raise ValueError("请同时填写有效的板材长度和宽度。")
        for unit, value in self.prices.items():
            if unit not in PRICE_UNITS or not math.isfinite(value) or value < 0:
                raise ValueError(f"请核对按{unit}计价的单价。")
        if self.logo and not Path(self.logo).is_file():
            raise ValueError("公司标志文件已移动或无法读取，请重新选择或移除。")

    def quote_config(self):
        return {
            "quote_title": self.title.strip() or "全屋定制产品报价表",
            "factory_name": self.company,
            "factory_phone_boss": "    ".join(filter(None, [self.contact, self.company_phone])),
            "factory_addr": self.company_address,
            "customer": self.customer,
            "customer_phone": self.customer_phone,
            "address": self.address,
            "project": self.project,
            "mat_note": self.note,
        }


@dataclass
class Result:
    filename: str
    workbook: str
    counts: dict[str, int]
    issues: list[dict] = field(default_factory=list)
    previews: dict[str, tuple[list[str], list[list[str]], int]] = field(default_factory=dict)
    folder: str = ""
    outlines: list[dict] = field(default_factory=list)
    fit_cases: list[dict] = field(default_factory=list, repr=False)
    locator: bytes = field(default=b"", repr=False)
    sources: list[dict] = field(default_factory=list, repr=False)


def read_profile(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("公司资料的格式不正确。")
    return {k: data[k] for k in PROFILE_FIELDS if isinstance(data.get(k), str)}


def save_profile(path: Path, project: Project):
    """仅在明确选择记住资料时保存供货方。公司标志保留路径，不复制图片。"""
    values = {k: getattr(project, k) for k in PROFILE_FIELDS}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temp = Path(file.name)
            json.dump(values, file, indent=2, ensure_ascii=False)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def source_paths(paths):
    """文件夹只读当前层 CAD 图纸，防止把上一次导出的多种 CSV 一并当成下料表。"""
    good, warnings = [], []
    for raw in paths:
        path = Path(raw)
        try:
            if path.is_dir():
                items = sorted(
                    p for p in path.iterdir() if p.suffix.lower() in (".dxf", ".dwg") and p.is_file()
                )
                if not items:
                    warnings.append(f"{path.name} 当前层没有 DWG 或 DXF 文件。")
                good.extend(items)
            elif path.suffix.lower() in (".dwf", ".dwfx"):
                warnings.append(f"{path.name} 需要从 CAD 源图另存为 DXF，修改后缀无效。")
            elif (
                path.suffix.lower() not in {".dxf", ".dwg", ".csv", ".xlsx", *SCAN_SUFFIXES}
                or not path.is_file()
            ):
                warnings.append(f"跳过无法读取或格式不支持的文件 {path.name}。")
            else:
                good.append(path)
        except OSError as exc:
            warnings.append(f"{path.name} 无法读取。{exc}")
    return list(dict.fromkeys(p.absolute() for p in good)), warnings
