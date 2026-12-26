# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""图块的分类和显示值。汇总导出与平面定位共用同一个分类器。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BlockLabel:
    category: str
    code: str = ""
    value: str = ""
    extra: str = ""

    @property
    def title(self):
        if self.category == "图名/大样标题":
            return " ".join(v for v in (self.value, self.code) if v)
        return self.code if self.category == "立面/节点索引" else ""

    @property
    def text(self):
        return "\n".join(part for part in (self.category, self.code, self.value, self.extra) if part)


def _pair(a, b):
    return f"{a}-{b}" if a and b else (a or b)


def describe(block) -> BlockLabel | None:
    name, a = block.name, block.attrs
    if block.layer == "PH-页码编号" or name == "A$C1D996BF6":
        return None
    if name == "dop_材料标注":
        return BlockLabel("材料标注", _pair(a.get("NUM1", ""), a.get("NUM2", "")), a.get("NUM3", ""))
    if name == "dop_门表索引号":
        return BlockLabel("门表索引", _pair(a.get("NUM2", ""), a.get("NUM1", "")))
    if name == "dop_地坪标高":
        return BlockLabel("地坪标高", value=a.get("NUM", ""))
    if name == "dop_立面标高1":
        return BlockLabel("立面标高", value=a.get("1", ""))
    if name == "dop_壁灯":
        return BlockLabel("灯具符号", value="壁灯")
    if not a:
        return None
    if name.startswith("*U"):
        title = a.get("立面图", "") or a.get("图名", "")
        if title:
            scale = a.get("Scale:1:30", "") or next((v for v in a.values() if "Scale:" in v), "")
            return BlockLabel("图名/大样标题", f"#{a['A']}" if a.get("A") else "", title, scale)
        num = a.get("NUM2", "") or a.get("XX-XX-XX", "") or a.get("图号", "")
        if num:
            return BlockLabel("立面/节点索引", _pair(num, a.get("NUM1", "") or a.get("1", "")))
    joined = " | ".join(f"{k}={v}" for k, v in sorted(a.items()))
    return BlockLabel("其他动态块" if name.startswith("*U") else "其他带属性块", value=joined)


def summary_label(row):
    return BlockLabel(*(str(row.get(key, "")) for key in ("类别", "编码/索引", "名称/值", "比例/附加信息")))
