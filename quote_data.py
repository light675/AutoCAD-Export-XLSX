# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""读取不同来源的下料 CSV。标识符始终按文本处理，不猜测缺失的价格。"""

from __future__ import annotations

import csv
import io
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cutlist_parser import (
    FORMULA_RE,
    code_key,
    dimensions,
    join_thickness,
    normalize_text,
    numeric_text,
    parse_qty,
    parse_valid_date,
)

PREFIX_MAP = {
    "B": "B 墙板/饰板",
    "T": "T 天花板/立板",
    "D": "D 地脚线",
    "G": "G 定制柜体",
    "X": "X 线条/弧线",
    "HB": "HB 弧板/烤漆门",
    "HX": "HX 弧线备料",
    "Z": "Z 桌台",
    "L": "L 顶立板",
}


UNITS = ("平方", "米", "件", "套", "个", "项", "车")
ACTIONS = ("计入", "待核", "排除")
UNIT_ALIASES = {
    "㎡": "平方",
    "m2": "平方",
    "平方米": "平方",
    "m": "米",
    "延米": "米",
    "块": "件",
    "片": "件",
    "根": "件",
    "张": "件",
    "pcs": "件",
}
ALIASES = {
    "部件名称": ("名称", "板件名称", "品名", "产品名称", "零件名称", "name", "part name"),
    "部件编号": ("编号", "板件编号", "零件编号", "产品编号", "编码", "code", "part no", "id"),
    "长(mm)": ("长度", "长", "长度mm", "length", "lengthmm", "L"),
    "宽(mm)": ("宽度", "宽", "宽度mm", "width", "widthmm", "W"),
    "厚(mm)": ("厚度", "厚", "厚度mm", "thickness", "thicknessmm", "T"),
    "规格": (
        "尺寸",
        "规格尺寸",
        "规格mm",
        "尺寸mm",
        "规格尺寸mm",
        "长×宽×厚",
        "长*宽*厚",
        "长x宽x厚",
        "规格长×宽×厚",
        "size",
        "L*W*T",
        "LxWxT",
    ),
    "数量": ("件数", "块数", "片数", "数量件", "数量块", "qty", "quantity"),
    "下单日期": ("日期", "date"),
    "客户姓名": ("客户", "客户名称", "client"),
    "备注/工艺": ("备注", "工艺", "note", "remark"),
    "单价": ("单价元", "单价元/㎡", "price", "unit price"),
    "单位": ("计价单位", "unit"),
}


def _key(text: str) -> str:
    return re.sub(r"[\s_()【】\[\]]", "", normalize_text(text).casefold())


def expand_spec(row: dict):
    """接受完整三维规格。与分列尺寸或数量矛盾时保留两种原值并交给人核对。"""
    raw = row.get("规格")
    if not raw:
        return
    spec = join_thickness(normalize_text(raw).strip())
    match = FORMULA_RE.fullmatch(spec)
    try:
        if not match:
            raise ValueError("核对规格")
        dims = dimensions(match)
        for key, value in zip(("长(mm)", "宽(mm)", "厚(mm)"), dims):
            if row.get(key):
                existing = number(row[key], dim=True)
                if existing is None or not math.isclose(existing, value):
                    raise ValueError("规格与分列尺寸不符")
            else:
                row[key] = numeric_text(value)
        if match["count"] or match["pieces"]:
            quantity = parse_qty(match["count"], match["pieces"])[0]
            if row.get("数量") and number(row["数量"], quantity=True) != quantity:
                raise ValueError("规格与数量列不符")
            if not row.get("数量"):
                row["数量"] = str(quantity)
                if match["operator"] in ("*", "×", "x", "X", "✕", "✖", "∗") and not match["unit"]:
                    row["数量来源"] = "第四项作数量(待核)"
        if re.search(r"(?:W|宽).*?(?:D|深).*?(?:H|高)", spec, re.I):
            raise ValueError("核对设备外形")
    except ValueError as exc:
        row["疑似待复核/提示"] = "，".join(filter(None, (row.get("疑似待复核/提示"), str(exc))))


def read_csv(path: Path) -> list[dict]:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
    if not text.strip():
        raise ValueError("CSV 为空")
    text = text.lstrip("\r\n")
    text = re.sub(r"^sep=[,;\t]\r?\n", "", text, count=1, flags=re.I)
    if not text.strip():
        raise ValueError("CSV 缺少表头")
    header = text.splitlines()[0]
    sep = max(",;\t", key=header.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
    names = [s.strip() for s in next(reader)]
    canonical = {_key(alias): name for name, aliases in ALIASES.items() for alias in (name, *aliases)}
    # 显式标准列优先，避免把同时存在的“产品名称”和“部件名称”混为一列。
    fields, units = [], {}
    for col in names:
        name = _key(col)
        target = canonical.get(name, col)
        unit_match = re.fullmatch(r"(.+?)(毫米|厘米|公分|米|cm|mm|m)", name)
        if unit_match:
            dim = canonical.get(unit_match[1])
            if dim in ("长(mm)", "宽(mm)", "厚(mm)"):
                target = dim
                if unit_match[2] not in ("mm", "毫米"):
                    units[dim] = unit_match[2]
        if target != col and target in names:
            if target in ("长(mm)", "宽(mm)", "厚(mm)"):
                raise ValueError(f"CSV 同时包含 {col} 和 {target}，请只保留一列尺寸")
            target = col
        if target and target in fields:
            raise ValueError(f"CSV 重复列 {target}，请确认表头")
        fields.append(target)
    required = ("部件名称",) if "规格" in fields else ("部件名称", "长(mm)", "宽(mm)", "数量")
    missing = [key for key in required if key not in fields]
    if missing:
        raise ValueError("CSV 缺少列 " + "、".join(missing) + "。请使用下料明细或最新定稿表。")
    result = []
    for row in reader:
        if not any(s.strip() for s in row):
            continue
        if len(row) > len(fields) and any(row[len(fields) :]):
            raise ValueError(f"CSV 第 {reader.line_num} 行超出表头列数，请检查引号和分隔符")
        record = {k: v.strip() for k, v in zip(fields, row) if k}
        if not record.get("原始行"):
            record["原始行"] = " | ".join(row)
        for key, unit in units.items():
            value = record.get(key)
            if value and number(value) is not None:
                record[key] = value + unit
        expand_spec(record)
        result.append(record)
    return result


def number(value, *, dim=False, quantity=False):
    s = normalize_text("" if value is None else str(value)).strip()
    if not s:
        return None
    if quantity:
        s = re.sub(r"(?:件|只|张|个|块|根|条|片|扇|套|pcs?)$", "", s, flags=re.I).strip()
        if s and not s[0].isdigit():
            try:
                return parse_qty(None, s)[0]
            except (KeyError, ValueError):
                return None
    scale = 1
    if dim:
        match = re.search(r"(mm|厘米|毫米|公分|cm|m|米)$", s, re.I)
        if match:
            scale = {"厘米": 10, "公分": 10, "cm": 10, "米": 1000, "m": 1000}.get(match[1].lower(), 1)
            s = s[: match.start()].strip()
    if not re.fullmatch(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", s):
        return None
    result = float(s.replace(",", "")) * scale
    if not math.isfinite(result):
        return None
    return int(result) if result.is_integer() else result


def prefix_label(code: str) -> str:
    if not code:
        return "无编号组件"
    m = re.match(r"^[A-Za-z]+", code)
    return PREFIX_MAP.get(m[0].upper(), "其他") if m else "其他"


def date_value(value):
    raw = str(value or "").removesuffix(".0")
    valid = parse_valid_date(raw)
    return datetime.strptime(valid, "%Y%m%d").date() if valid else raw


def natural_key(text):
    return tuple((1, int(v)) if v.isdecimal() else (0, v.casefold()) for v in re.split(r"(\d+)", text))


@dataclass
class Line:
    source: dict
    code: str
    frame: str
    name: str
    category: str
    size: list
    pieces: int | float | None
    price: int | float | None
    unit: str
    action: str
    reason: str

    @property
    def key(self):
        return self.source.get("客户姓名", ""), not self.code, code_key(self.code) or self.frame

    @property
    def remark(self):
        return "，".join(filter(None, (self.reason, self.source.get("备注/工艺", ""))))


def prepare_lines(rows: list[dict]) -> list[Line]:
    result = []
    clients = {r["客户姓名"] for r in rows if r.get("客户姓名")}
    for row in rows:
        code = str(row.get("部件编号", "")).strip()
        frame = str(row.get("图框ID", "")).strip()
        name = row.get("部件名称", "") or ""
        status = row.get("版本状态", "")
        flags = row.get("疑似待复核/提示", "")
        source = row.get("数量来源", "")
        note = row.get("备注/工艺", "")
        size = [number(row.get(k), dim=True) for k in ("长(mm)", "宽(mm)", "厚(mm)")]
        qty = number(row.get("数量"), quantity=True)
        price = number(row.get("单价"))
        cabinet = row.get("类别") == "疑似整柜外廓"
        unit = normalize_text(row.get("单位") or ("套" if cabinet else "平方")).casefold()
        unit = UNIT_ALIASES.get(unit, unit)
        reasons = []
        if len(clients) > 1:
            reasons.append(row.get("客户姓名") or "客户不明")
        if "冲突" in status:
            reasons.append("版本冲突 " + frame)
        elif "无日期" in status or "日期不明" in status:
            reasons.append("缺日期 " + frame)
        elif "无图框" in status:
            reasons.append("未归框")
        elif "待核" in status:
            reasons.append(status)
        if not code and "无图框" not in status:
            reasons.append("无编号")
        if not name:
            reasons.append("缺名称")
        if "疑重复" in row.get("去重建议", "") or row.get("重复组/核查组"):
            reasons.append("疑重复 " + str(row.get("重复组/核查组", "")))
        if flags:
            reasons.append(flags)
        elif any(k in note for k in ("复尺", "待核", "待确认", "预长", "待定")):
            reasons.append("工艺待核")
        if source == "未写默认1" or "待核" in source:
            reasons.append("核对数量")
        if cabinet:
            reasons.append("疑似整柜")
        if any(v is None or v <= 0 for v in size):
            reasons.append("核对尺寸")
        if qty is None or qty <= 0:
            reasons.append("件数无效")
        elif not float(qty).is_integer():
            reasons.append("核对数量")
        if unit not in UNITS:
            reasons.append("核对单位 " + unit)
            unit = ""
        if (price is None and row.get("单价")) or (price is not None and price < 0):
            reasons.append("核对单价")
            price = None
        action = "待核" if reasons else "计入"
        if (
            status.startswith(("历史旧版", "同日重复框", "汇总表参考", "框外候选"))
            or "作废" in status + flags + note
        ):
            action = "排除"
            reasons.insert(0, status if "作废" not in status + flags + note else "作废")
        result.append(
            Line(
                row,
                code,
                frame,
                name,
                prefix_label(code),
                size,
                qty,
                price,
                unit,
                action,
                "，".join(dict.fromkeys(reasons)),
            )
        )
    return sorted(
        result,
        key=lambda r: (
            r.key[0],
            r.key[1],
            natural_key(r.key[2]),
            r.key[2],
            str(r.source.get("下单日期", "")),
            natural_key(r.frame),
        ),
    )
