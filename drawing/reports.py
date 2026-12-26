# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扩展清单的共享规格。CSV、Excel 和桌面预览复用相同列名和顺序。"""

from __future__ import annotations

from dataclasses import dataclass

from .cabinet.exchange import ANGLES, BOUND_HIGH, BOUND_LOW, CENTER, COLUMNS, SIZE

CABINET_NUMBERS = {
    *CENTER,
    *SIZE,
    *ANGLES,
    *BOUND_LOW,
    *BOUND_HIGH,
    "面间隙(mm)",
    "接触面积(mm²)",
    "读数",
    "检查终点(°)",
    "进入(°)",
    "离开(°)",
    "实测(°)",
    "穿入(mm)",
    "未决对象",
    "净宽差(mm)",
    "侧高差(mm)",
    "深度差(mm)",
    "试拼件数",
}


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
            "读取方式": 17,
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
        "所有扫描明细默认待核。置信度是本行最低 OCR 分数。直接读取的 PDF 文字不打分，请对照原图。",
        {
            "定位号": 15,
            "页码": 9,
            "类型": 13,
            "识别原文": 60,
            "置信度": 13,
            "核查提示": 38,
            "关联标注": 22,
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
    Report(
        "panels",
        "三维板件",
        "请按柜号独立核查。各板件绕中心依次沿世界 X、Y、Z 轴旋转，尺寸为旋转前的局部尺寸。",
        {key: {"部件名称": 25, "来源": 38, "柜号": 20}.get(key, 16) for key in COLUMNS},
    ),
    Report(
        "geometry",
        "三维问题",
        "请按编号回查三维板件与实际图纸。干涉值为最小平移量。推演模型的结论仅适用于输入的假设。",
        {
            "级别": 12,
            "核查项目": 23,
            "柜号": 19,
            "关联板件": 24,
            "名称": 32,
            "读数": 15,
            "单位": 10,
            "说明": 65,
        },
    ),
    Report(
        "contacts",
        "接触关系",
        "几何面接触不代表已经固定。负间隙表示公差内的穿入，法向量按世界 X、Y、Z 排列。",
        {
            "柜号": 20,
            "板件 A": 16,
            "板件 B": 16,
            "名称 A": 25,
            "名称 B": 25,
            "面间隙(mm)": 16,
            "接触面积(mm²)": 19,
            "A 指向 B 的法向": 32,
        },
    ),
    Report(
        "door_travel",
        "开门轨迹",
        "每扇门独立旋转，其他板件静止。记录首个干涉区间，实测为其中一个姿态。区间可能被检查终点截断。斜板只列实测角度。",
        {
            "柜号": 18,
            "门板": 14,
            "铰链": 11,
            "检查终点(°)": 16,
            "结果": 20,
            "障碍板件": 16,
            "进入(°)": 14,
            "离开(°)": 14,
            "实测(°)": 14,
            "穿入(mm)": 15,
            "未决对象": 14,
        },
    ),
    Report(
        "geometry_notes",
        "检查条件",
        "本次模型的推演假设、单位与未覆盖对象。",
        {"序号": 11, "检查说明": 100},
    ),
    Report(
        "fit_summary",
        "二维切料试拼",
        "仅供核对。按表内框架板尺寸假设接法和板位，差值取绝对值。开槽、盖位和退位可能造成尺寸差，须回图确认。",
        {
            "图框 / 柜号": 17,
            "部件编号": 16,
            "核对重点": 32,
            "假设接法": 18,
            "参考宽×深×高(mm)": 28,
            "净宽差(mm)": 15,
            "侧高差(mm)": 15,
            "深度差(mm)": 15,
            "试拼件数": 14,
            "框架报价行": 24,
            "待核报价行": 28,
            "未拼报价行": 26,
        },
    ),
)
