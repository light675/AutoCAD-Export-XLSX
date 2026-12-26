# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""板件词典及负面语境。工艺描述中的槽、孔、安装位置不直接视作板件名。"""

from __future__ import annotations

import re
import unicodedata

TERMS = {
    "左侧板": ("左旁板", "左立板", "左山板", "left side panel", "left gable"),
    "右侧板": ("右旁板", "右立板", "右山板", "right side panel", "right gable"),
    "侧板": ("旁板", "侧立板", "山板", "side panel", "gable"),
    "固定层板": ("固层板", "固定搁板", "fixed shelf"),
    "活动层板": ("活层板", "活动搁板", "可调层板", "adjustable shelf"),
    "层板": ("横隔板", "搁板", "置物板", "shelf"),
    "竖隔板": ("中竖板", "中立板", "竖分板", "中间立板", "中隔板", "vertical divider"),
    "立板": ("竖板", "竖向板", "upright"),
    "隔板": ("隔断板", "divider", "partition"),
    "顶板": ("柜顶板", "上盖板", "上顶板", "顶盖板", "top panel"),
    "底板": ("柜底板", "下盖板", "下底板", "底托板", "bottom panel", "base panel"),
    "背板": ("后背板", "柜背板", "后板", "back panel"),
    "门板": ("柜门", "平开门板", "door panel", "door"),
    "抽屉面板": ("抽面", "抽屉前板", "drawer front"),
    "抽屉侧板": ("抽侧", "抽屉侧帮", "drawer side"),
    "抽屉底板": ("抽底板", "抽底", "drawer bottom"),
    "抽屉背板": ("抽后板", "抽后帮", "drawer back"),
    "踢脚板": ("地脚板", "踢脚线", "地脚线", "toe kick", "plinth"),
    "封板": ("顶封板", "侧封板", "收口板", "封口板", "filler panel"),
    "收边条": ("收口条", "压边条", "装饰条", "封口条", "收边线", "trim strip"),
    "挡板": ("后挡板", "前挡板", "挡水板", "挡条"),
    "拉条": ("横拉条", "前拉条", "后拉条", "连接条", "stretcher"),
    "挂条": ("吊柜挂条", "挂墙条", "挂板条", "cleat"),
    "护墙板": ("墙板", "墙面板", "wall panel"),
    "饰面板": ("装饰板", "饰板", "见光板", "装饰面板", "木饰面板"),
    "台面板": ("桌面板", "台面", "桌面", "countertop", "tabletop"),
    "弧板": ("弧形板", "圆弧板", "弯板", "curved panel"),
    "门套板": ("门套线", "门套", "door casing"),
    "横板": ("横向板",),
    "灯槽板": ("灯带板", "灯箱板"),
    "吊顶板": ("天花板", "天花饰板"),
    "线条": ("木线条", "装饰线条"),
    "整柜": ("衣柜", "鞋柜", "书柜", "储物柜", "吊柜", "地柜", "电视柜", "玄关柜", "酒柜", "高柜"),
}
ALIASES = {term.casefold(): label for label, alternates in TERMS.items() for term in (label, *alternates)}
_PATTERN = re.compile("|".join(re.escape(v) for v in sorted(ALIASES, key=len, reverse=True)), re.IGNORECASE)
_NEGATIVE_AFTER = re.compile(
    r"^\s*(?:的)?(?:安装|留空|留槽|槽|孔|厚度|间隙|位置|铰链|合页|拉手|轨道|五金|尺寸参考|螺丝|连接孔|打孔|开槽|托孔|预留|.{0,6}对接|.{0,4}包装|.{0,4}对齐)"
)
_NEGATIVE_BEFORE = re.compile(
    r"(?:用于|配合|装在|安装在|避开|预留|减去|靠近|不含|不做|不要|取消|开|挖|留|除去|扣除|非|距|跟|配套|搭配|靠|随)\s*$"
)
_PROCESS = (
    "双面",
    "封边",
    "打孔",
    "开槽",
    "见光",
    "喷漆",
    "烤漆",
    "倒角",
    "圆角",
    "弧形",
    "灯带",
    "拉手",
    "导轨",
    "铰链",
    "铰杯",
    "杯孔",
    "滑轨",
    "层板托",
    "层板钉",
    "玻璃",
    "实木",
    "多层板",
    "颗粒板",
    "白色",
    "固定",
    "活动",
    "备用",
    "预留",
)


ALLOWED_HINTS = frozenset(TERMS).union(_PROCESS)


def terms(text: str) -> list[str]:
    source = unicodedata.normalize("NFKC", text).casefold()
    labels = []
    for m in _PATTERN.finditer(source):
        if m[0].isascii() and (
            (m.start() > 0 and source[m.start() - 1].isascii() and source[m.start() - 1].isalpha())
            or (m.end() < len(source) and source[m.end()].isascii() and source[m.end()].isalpha())
        ):
            continue
        if _NEGATIVE_BEFORE.search(source[max(0, m.start() - 8) : m.start()]) or _NEGATIVE_AFTER.search(
            source[m.end() : m.end() + 8]
        ):
            continue
        labels.append(ALIASES[m[0]])
    if len(labels) > 1 and "整柜" in labels:
        labels = [key for key in labels if key != "整柜"]
    # “活动层板 / 层板”保留更具体的名称。左、右同时存在时仍为歧义。
    return list(dict.fromkeys(x for x in labels if not any(y != x and y.endswith(x) for y in labels)))


def safe_hints(*values: str) -> list[str]:
    """只输出固定词表中的词。不会返回任意备注、项目名、文件路径、电话或图纸文字。"""
    result = []
    for text in values:
        result.extend(terms(text))
        result.extend(process for process in _PROCESS if process in text)
    return list(dict.fromkeys(result))[:12]
