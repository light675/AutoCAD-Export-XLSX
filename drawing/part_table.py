# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""表格导入和补名使用相同的表头、行号、数值单位与合计行规则。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from drawing.columns import DIMS, Field, dimension_header, identify
from drawing.quote_template import LEDGER, PRINT
from drawing.tabular import Sheet
from quote_data import expand_spec

IGNORE_TITLES = {
    "实测索引",
    "板件定位",
    "逐项核对",
    "核验提示",
    "AI 复核",
    "三维板件",
    "扫描原文",
    "文字定位",
    "程序日志",
    "核查清单",
    "补名记录",
    "补名复核",
    "依据明细",
    "版次概览",
    "差异清单",
    "来源明细",
    "接触关系",
    "开门轨迹",
    "三维问题",
    "二维切料试拼",
}
TOTALS = re.compile(r"^(小计|总计|合计|安装费|运费|含税|大写|subtotal|total)(?:$|[ ：:（(])", re.IGNORECASE)


@dataclass(frozen=True)
class Header:
    sheet: str
    row: int
    data: int
    name_column: int
    append: bool


def _header_cells(row):
    fields = {}
    for index, label in enumerate(row):
        value = re.sub(r"[\s\n]", "", label)
        if value in ("对应报价表行", "报价行", "原报价行"):
            fields[index] = Field("对应报价行")
        elif value in ("工艺与核对事项", "备注/状态", "附加说明", "工艺标签", "标注"):
            fields[index] = Field("备注/工艺")
        elif value in (
            "报价状态",
            "版本状态",
            "数量来源",
            "类别",
            "构件大类",
            "墙号",
            "构件",
            "纹理",
            "材质饰面",
            "计价复核",
            "AI意见",
            "疑似待复核/提示",
            "重复组/核查组",
            "去重建议",
        ):
            fields[index] = Field(value)
        elif value in ("单价(手填)", "单价（手填）"):
            fields[index] = Field("单价")
        elif field := identify(label):
            fields[index] = field
    return fields


def _legacy_categories(sheet, row, fields):
    """早期打印版的“产品名称”整组合并，每块板件的名称单列在“分类”。"""
    titles = ["".join(v.split()) for v in row]
    printed = (
        sheet.title == PRINT
        and titles[:4] == ["序号", "产品名称", "分类", "规格尺寸(mm)"]
        and titles[6:9] == ["件数", "数量", "单位"]
    )
    ledger = (
        sheet.title == LEDGER
        and titles[:6] == ["对应报价表行", "下单日期", "构件大类", "部件编号", "产品名称", "分类"]
        and "报价状态" in titles
        and "件数" in titles
    )
    if printed or ledger:
        column = 1 if printed else 4
        fields[column] = Field("产品组")
        fields[column + 1] = Field("部件名称")


def locate(sheet: Sheet):
    """原版报表将规格合并在首行，长宽厚放在下一行。下层字段覆盖合并标题。"""
    for pos, row in enumerate(sheet.rows[:80]):
        fields = _header_cells(row)
        _legacy_categories(sheet, row, fields)
        offset = 1
        if pos + 1 < len(sheet.rows):
            secondary = _header_cells(sheet.rows[pos + 1])
            if (
                len({f.key for f in secondary.values()} & set(DIMS)) >= 2
                and {"部件名称", "部件编号", "规格"} & {f.key for f in fields.values()}
                and "部件名称" not in {f.key for f in secondary.values()}
            ):
                for start, parent in fields.items():
                    if parent.key == "规格" and parent.unit:
                        for i in range(start, start + 3):
                            axis = secondary.get(i)
                            if axis and axis.key in DIMS and not axis.unit:
                                secondary[i] = Field(axis.key, parent.unit)
                fields = {idx: f for idx, f in fields.items() if f.key != "规格"}
                fields.update(secondary)
                offset = 2
        if not dimension_header(f.key for f in fields.values()):
            continue
        name_cells = [c for c, f in fields.items() if f.key == "部件名称"]
        if len(name_cells) > 1:
            exact = [c for c in name_cells if sheet.cell(pos, c).strip() in ("部件名称", "板件名称")]
            if len(exact) != 1:
                raise ValueError(f"工作表「{sheet.title}」有多个名称列，请保留一个明确的部件名称列。")
            name_cells = exact
            fields = {i: f for i, f in fields.items() if f.key != "部件名称" or i in exact}
        if any(sum(f.key == key for f in fields.values()) > 1 for key in DIMS):
            raise ValueError(f"工作表「{sheet.title}」含重复的尺寸列，请核对表头。")
        if len(name_cells) == 0 and not (
            {"部件编号", "图层", "备注/工艺", "数量", "原始行"} & {f.key for f in fields.values()}
        ):
            continue
        column = name_cells[0] + 1 if name_cells else sheet.width + 1
        return Header(sheet.title, pos + 1, pos + offset + 1, column, not name_cells), fields
    return None


def cell_text(sheet: Sheet, r: int, c: int):
    return "" if (r, c) in sheet.formulas else sheet.cell(r, c).strip()


def row_data(sheet: Sheet, row: int, fields):
    result = {}
    for column, field in fields.items():
        text = cell_text(sheet, row, column)
        if not text:
            continue
        key = field.key
        if key in ("备注/工艺", "原始行") and key in result:
            result[key] += " ｜ " + text
        elif key not in result:
            result[key] = field.format(text)
    if "规格" in result:
        expand_spec(result, unit=next((field.unit for field in fields.values() if field.key == "规格"), ""))
    return result
