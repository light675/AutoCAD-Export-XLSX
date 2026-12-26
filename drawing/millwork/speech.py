# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把原话分到具体构件，保留有明确轴顺序、数量用途与单位的尺寸依据。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from .fields import INDEX

NUMBER = r"\d+(?:\.\d+)?"
UNIT = r"毫米|厘米|公分|米|mm|cm|m"
_MEASURE = re.compile(r"(?<![a-z0-9.+\-])" + NUMBER + r"(?:\s*(?:" + UNIT + r"))?(?![a-z0-9²³]|[.]\d)", re.I)
_ID = re.compile(r"(?<![a-z0-9_-])[a-z][a-z0-9_-]{0,14}(?![a-z0-9_-])", re.I)
_HEADS = {
    "项目资料": "project",
    "项目": "project",
    "墙面定位": "walls",
    "墙面": "walls",
    "墙体": "walls",
    "护墙板": "cladding",
    "门套": "casings",
    "柜子": "cabinets",
    "储物柜": "cabinets",
    "玄关柜": "cabinets",
    "电视柜": "cabinets",
    "柜体": "cabinets",
    "衣柜": "cabinets",
    "书柜": "cabinets",
    "餐边柜": "cabinets",
    "鞋柜": "cabinets",
    "固定避让区": "obstacles",
    "避让区": "obstacles",
    "插座": "obstacles",
}
ALIASES = {
    "title": ("项目名", "项目"),
    "revision": ("版次", "版本"),
    "customer": ("客户",),
    "company": ("公司名", "公司"),
    "surveyor": ("测量人",),
    "measurement": ("依据",),
    "width": ("宽度", "宽"),
    "height": ("高度", "高"),
    "depth": ("深度", "深"),
    "room": ("空间",),
    "face": ("位置",),
    "x": ("左距", "距左", "离左墙"),
    "z": ("底高", "离地"),
    "material": ("材质", "饰面"),
    "doors": ("门数", "柜门数", "门扇"),
    "shelves": ("每格层板", "每格搁板"),
    "dividers": ("竖隔板",),
    "pieces": ("分格",),
    "back": ("背板厚度",),
    "wall": ("所在墙", "靠墙"),
    "clear_depth": ("净空",),
    "hinge": ("首门铰链", "首扇合页", "首扇铰链在"),
}


def _numeric_label(section, prefix):
    """找紧挨数字的最长标记，避免把背板厚认成板厚、底高认成柜高。"""
    prefix = re.sub(r"\s*(?:改成|改为|为|是|[:=])?\s*$", "", prefix[-32:])
    candidates = [
        (len(label), f.key)
        for f in INDEX[section].fields
        if f.kind in {"mm", "count"}
        for label in (f.title, *ALIASES.get(f.key, ()))
        if prefix.endswith(label)
    ]
    return max(candidates)[1] if candidates else ""


_CODE = r"[A-Za-z][A-Za-z0-9_-]{0,14}"
_OWNER = re.compile(r"(?:编号\s*[:=]?\s*)?(" + _CODE + r")(?=\s|$|[,;、。:]|[\u3400-\u9fff])")
_WALL = re.compile(r"(?:墙号|所在墙|靠墙)\s*[:=]?\s*(" + _CODE + r")(?![a-zA-Z0-9_-])")
_BOUNDARY = re.compile(r"[,;。]\s*(?=(?:" + "|".join(_HEADS) + r")\s*[:=]?\s*(?:编号\s*)?[a-zA-Z])")
_AXIS = {"宽": "width", "高": "height", "深": "depth"}
# 数字相邻的逗号可能是千分位。紧接明确计数短语时才按下一项读取。
_CUT = re.compile(r"(?<!\d),|,(?!\d)|,(?=\d{1,2}\s*(?:扇|块|格|层))|[;、。]")
_NUM = NUMBER + r"(?:\s*(?:" + UNIT + r"))?"
_SEPARATOR = r"\s*[×xX*乘]\s*"
_CHAIN = re.compile(
    r"(原板|毛洞|外廓|柜体|墙面|净)?\s*([长宽高深](?:\s*[×xX*乘]?\s*[长宽高深]){1,2})"
    r"\s*(?:尺寸)?\s*(?:为|是|[:=])?\s*(" + _NUM + r"(?:" + _SEPARATOR + _NUM + r"){1,2})",
    re.I,
)
_COMPACT = re.compile(r"(毛洞宽|毛洞高|净高|宽度|高度|总深|深度|[宽高深])\s*[:=]?\s*(" + _NUM + r")", re.I)
_COUNTS = {
    "cabinets": (
        ("doors", r"(?:共|做)?(\d{1,3})扇(?:柜门|门板|门)"),
        ("shelves", r"每格(?:装|放|有)?(\d{1,3})(?:块|层)?(?:层板|搁板)"),
        ("dividers", r"(\d{1,3})块(?:竖隔板|中竖板)"),
    ),
    "cladding": (("pieces", r"(?:等分|平分|分)(?:为|成)?(\d{1,3})格"),),
}


@dataclass(frozen=True)
class Fragment:
    """同一原文行可包含多个对象，后面的依据只归属本片段。"""

    section: str
    owner: str
    content: str

    @property
    def phrases(self):
        return [v.strip() for v in _CUT.split(self.content) if v.strip()]

    @property
    def walls(self):
        return {m[1].upper() for m in _WALL.finditer(self.content)}

    def check_id(self, key, value):
        walls = self.walls
        if key == "id" and self.owner:
            return value == self.owner
        if key == "wall" and walls:
            return value in walls and value != self.owner
        codes = {m[0].upper() for m in _ID.finditer(self.content)}
        if key == "id" and self.section != "walls":
            codes -= walls
        return value in codes and value not in {"M", "CM", "MM"} and value != self.owner


def fragments(line):
    for part in _BOUNDARY.split(unicodedata.normalize("NFKC", line)):
        part = part.strip()
        head = next((k for k in _HEADS if part.startswith(k)), "")
        section = _HEADS.get(head, "")
        content = part[len(head) :].lstrip(" :=、,")
        owner = ""
        if section == "project" and part.startswith(("项目名", "项目名称")):
            content = part
        elif section and section != "project" and (code := _OWNER.match(content)):
            owner = code[1].upper()
            content = content[code.end() :].lstrip(" :=、,")
        yield Fragment(section, owner, content)


@dataclass(frozen=True)
class Term:
    field: str
    token: str
    # 数值尾部的计数单位只能支持数量，不能用于长度。
    counted: bool = False


def _keys(section, prefix, axes):
    if len(axes) != len(set(axes)):
        return ()
    if prefix == "原板" and section == "project" and set(axes) == {"长", "宽"}:
        return tuple("stock_length" if a == "长" else "stock_width" for a in axes)
    if section not in {"walls", "cladding", "casings", "cabinets", "obstacles"}:
        return ()
    if prefix and section not in {
        "毛洞": {"casings"},
        "柜体": {"cabinets"},
        "外廓": {"cabinets"},
        "墙面": {"walls"},
        "净": {"walls"},
    }.get(prefix, set()):
        return ()
    if "长" in axes or "深" in axes and section != "cabinets":
        return ()
    return tuple(_AXIS[a] for a in axes)


def series(section, phrase):
    """只在整段字段无歧义时拆分。末尾统一写单位或分别写单位，不能混写后猜测。"""
    if re.search(r"\d\s+\d", phrase):
        return ()
    for key, pattern in _COUNTS.get(section, ()):
        if m := re.fullmatch(pattern, re.sub(r"\s+", "", phrase)):
            return (Term(key, m[1], True),)
    if m := _CHAIN.fullmatch(phrase):
        keys = _keys(section, m[1], re.findall("[长宽高深]", m[2]))
        tokens = re.split(_SEPARATOR, m[3])
        if len(keys) != len(tokens):
            return ()
        units = [re.search(r"(?:" + UNIT + r")$", value, re.I) for value in tokens]
        if units[-1] and not any(units[:-1]):
            tokens = [v + units[-1][0] for v in tokens[:-1]] + [tokens[-1]]
        elif any(units) and not all(units):
            return ()
        return tuple(Term(key, value) for key, value in zip(keys, tokens, strict=True))
    compact = re.sub(r"\s+", "", phrase)
    matches = list(_COMPACT.finditer(compact))
    if not 2 <= len(matches) <= 3 or "".join(m[0] for m in matches) != compact:
        return ()
    if any(m[1].startswith("毛洞") for m in matches) and section != "casings":
        return ()
    keys = _keys(section, "", [next(c for c in m[1] if c in _AXIS) for m in matches])
    if not keys:
        return ()
    tokens = [m[2] for m in matches]
    if any(re.search(UNIT, t, re.I) for t in tokens) and not all(re.search(UNIT, t, re.I) for t in tokens):
        return ()
    return tuple(Term(k, v) for k, v in zip(keys, tokens, strict=True))


def ambiguous(phrase):
    """未知顺序的乘式、缺单位的连写尺寸和 1米8 这类口语不拆成单个数字。"""
    if re.search(r"\d\s*(?:" + UNIT + r")?\s*[x×*乘]\s*\d|\d\s*(?:" + UNIT + r")\s*\d", phrase, re.I):
        return True
    compact = re.sub(r"\s+", "", phrase)
    return (
        len(_COMPACT.findall(compact)) >= 2 and "".join(m[0] for m in _COMPACT.finditer(compact)) == compact
    )


def evidence(section, fragment):
    """列出原文中的单个数字。过滤无标签连乘式、千分位、英寸、面积及不完整的小数。"""
    for phrase in fragment.phrases:
        if terms := series(section, phrase):
            yield from terms
            continue
        if ambiguous(phrase):
            continue
        for m in _MEASURE.finditer(phrase):
            tail = phrase[m.end() :].lstrip()
            if re.match(r"(?:英寸|寸|尺|分米|平方|公尺|英尺|°|%|[米厘毫])", tail):
                continue
            if re.match(r",\d", tail) or re.search(r"\d,$", phrase[: m.start()]):
                continue
            label = _numeric_label(section, phrase[: m.start()])
            counted = bool(re.match(r"^(?:扇|个|格|张|件|块|层)", tail))
            yield Term(label, m[0], counted)
