# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""统一匹配表头，供扫描件、Excel 和表格补名使用。保留原表列号。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from quote_data import ALIASES, _key

DIMS = ("长(mm)", "宽(mm)", "厚(mm)")
EXTRA = {
    "部件名称": (
        "板件名",
        "部件名",
        "零件名",
        "构件名称",
        "板名",
        "零部件名称",
        "品项",
        "part",
        "item name",
        "产品/项目",
        "品名/规格名称",
        "产品项目",
        "板件/名称",
        "部件/项目",
    ),
    "部件编号": ("代号", "图纸编号", "构件编号", "部件号", "板号", "板件号", "零件号", "part id"),
    "长(mm)": ("长边", "长边mm", "板长", "成品长", "下料长", "宽(X)", "X尺寸"),
    "宽(mm)": ("短边", "短边mm", "板宽", "成品宽", "下料宽", "高(Y)", "Y尺寸"),
    "厚(mm)": ("板厚", "材料厚度", "成品厚", "Z尺寸"),
    "数量": ("数量pcs", "数量片", "数量个", "数量张", "数目", "count", "pcs"),
    "规格": ("规格型号", "板件规格", "外形尺寸", "尺寸规格", "长宽厚", "长宽高", "spec"),
    "备注/工艺": (
        "备注/文字",
        "框内文字备注",
        "工艺标签",
        "加工说明",
        "工艺与核对事项",
        "备注/状态",
        "加工工艺",
        "工艺说明",
        "说明",
        "加工备注",
        "描述",
        "备注文字",
    ),
    "原始行": ("原始标注", "原文", "图纸原文", "文字内容", "源文本", "原始内容", "识别原文"),
    "图层": ("文字图层", "图层名", "layer"),
    "材料": ("材质", "板材", "材料名称", "material"),
    "图框ID": ("图框", "图框编号", "柜号", "柜体编号", "柜体ID"),
    "图框Handle": ("所属图框Handle", "图框句柄", "所属图框句柄", "frame handle"),
    "所属图号/标题": ("图号及标题", "所属图号", "图号标题"),
    "布局": ("布局名称", "layout"),
    "处理": ("处理方式", "计价状态"),
}
LABELS = {
    _key(alias): name
    for name in ALIASES.keys() | EXTRA.keys()
    for alias in (name, *ALIASES.get(name, ()), *EXTRA.get(name, ()))
}
UNIT_RE = re.compile(r"(.+?)(毫米|厘米|公分|米|mm|cm|m)")


@dataclass(frozen=True)
class Field:
    key: str
    unit: str = ""

    def format(self, value: str) -> str:
        if (
            self.key in DIMS
            and self.unit
            and re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", value)
        ):
            return value + self.unit
        return value


def identify(label) -> Field | None:
    cleaned = _key(str(label or "")).strip("：:·-")
    match = UNIT_RE.fullmatch(cleaned)
    if match and LABELS.get(match[1]) in (*DIMS, "规格"):
        return Field(LABELS[match[1]], match[2])
    key = LABELS.get(cleaned)
    return Field(key) if key else None


def dimension_header(keys) -> bool:
    s = set(keys)
    return ("规格" in s and len(s & {"部件编号", "部件名称", "数量"}) >= 1) or (
        DIMS[0] in s
        and DIMS[1] in s
        and bool(s & {DIMS[2], "数量", "部件名称", "部件编号", "备注/工艺", "图层"})
    )
