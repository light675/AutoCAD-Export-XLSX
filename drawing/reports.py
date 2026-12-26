# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扩展清单的共享规格。CSV、Excel 和桌面预览复用相同列名和顺序。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Report:
    field: str
    title: str
    description: str
    widths: dict[str, int]

    def view(self):
        return self.field, self.title, self.description, self.widths

    def csv(self):
        return self.field, self.title, list(self.widths)


EXTRA_REPORTS = (
    Report(
        "ocr_pages",
        "扫描页索引",
        "旋转为顺时针角度，坐标基于摆正后的原分辨率，预览图在扫描复核目录内。",
        {
            "页码": 10,
            "明细": 10,
            "文字框": 11,
            "低分行": 12,
            "旋转": 11,
            "纠偏": 11,
            "像素宽": 12,
            "像素高": 12,
            "预览图": 28,
            "说明": 45,
        },
    ),
    Report(
        "ocr_lines",
        "扫描原文",
        "所有扫描明细默认待核。置信度为本行最低文字分数，请对照原图复核尺寸、数量和名称。",
        {
            "定位号": 15,
            "页码": 9,
            "类型": 13,
            "识别原文": 60,
            "置信度": 13,
            "核查提示": 33,
            "左": 10,
            "上": 10,
            "右": 10,
            "下": 10,
        },
    ),
    Report(
        "ocr_cells",
        "文字定位",
        "坐标单位为像素，原点位于摆正后页面左上角。通过定位号可查找整行及对应的报价明细。",
        {"定位号": 15, "页码": 9, "文字": 46, "置信度": 13, "左": 10, "上": 10, "右": 10, "下": 10},
    ),
)
