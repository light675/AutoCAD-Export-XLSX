# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""识别 CAD 中的拆单文字。保留原始行，无法确认的数量和尺寸交给人工核对。"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date

# 常见需提醒“待确认/改版/待复尺”的关键词
PENDING_KEYWORDS = ("作废", "待定", "待确定", "待确认", "预长", "复尺", "试用", "？", "?")

# 常见错别字映射提醒
TYPO_MAP = {
    "玄光": "疑似错字：玄光（疑为玄关）",
    "开光": "疑似错字：开光（疑为开关）",
    "筹板": "疑似错字：筹板（疑为层板/抽板）",
}

# 允许常用编号与带“号”的其他字母前缀，避开图号、材料号和半径。
PART_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:(?:HB|HX|BX|B|D|T|X|G|Z|L|A|C|K|P|Y|W|M|F|S)[-_]?\d{2,6}"
    r"(?:-\d+)*号?|[A-Z]{1,4}[-_]?\d{1,6}(?:-\d+)*号))(?![A-Za-z0-9])",
    re.IGNORECASE,
)
NON_PART_CODE_RE = re.compile(r"^(?:EL|DD|DT|DR|LP|PH|CT|GL|MT|PT|ST|UP|WD|PL|FD|TT|R)-?\d", re.I)
DATE_RE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})(?:(\d\d)(\d\d)|"
    r"\s*[-./年]\s*(\d{1,2})\s*[-./月]\s*(\d{1,2}))(?:日)?(?!\d)"
)
_CN = "零〇一二两三四五六七八九十"
CN_NUM_MAP = dict(zip(_CN, [0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10]))
_COUNT = rf"(?:\d+(?:\.\d+)?|[{_CN}百千万亿]+)"
_PIECES = r"(?:块|条|个|片|张|根|扇|组|套|件|只|支|pcs?)"
_VALUE = r"(?:(?:(?<![A-Za-z0-9_-])|(?<=[LWHDTx]))\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_AXIS = r"[长宽高厚深LWHDT]"
_UNIT = r"(?:毫米|厘米|公分|米|mm|cm|m)"
_DIM = rf"(?:{_AXIS}\s*[:=]?\s*)?{_VALUE}(?:\s*{_UNIT})?(?:\s*{_AXIS})?"
_TIMES = r"[*×xX✕✖∗]"
_QUANTITY_LABEL = r"(?:数量|件数|qty|quantity)\s*[:=]?"
FORMULA_RE = re.compile(
    rf"(?<![\d.])(?P<first>{_DIM})\s*{_TIMES}\s*"
    rf"(?P<second>{_DIM})\s*{_TIMES}\s*(?P<third>{_DIM})"
    rf"(?:\s*\)?\s*(?P<operator>=|{_TIMES}|,?\s*{_QUANTITY_LABEL}|共|计)\s*(?P<count>{_COUNT})(?:\s*(?P<unit>{_PIECES}))?"
    rf"|\s*(?P<pieces>{_COUNT})\s*{_PIECES})?",
    re.I,
)
ANY_MULT_RE = re.compile(rf"{_VALUE}\s*(?:{_UNIT})?\s*{_AXIS}?\s*{_TIMES}\s*{_AXIS}?\s*\d+", re.I)
# “900×450，厚18mm”和“900×450 18厚”必须有明确的厚度标记，且不跨越工艺文字。
_PAIR_VALUE = rf"{_VALUE}(?:\s*{_UNIT})?"
_PAIR_PATTERN = (
    rf"(?<![\d.])(?P<first>{_DIM})\s*{_TIMES}\s*(?P<second>(?:[宽W]\s*[:=]?\s*)?{_PAIR_VALUE}(?:\s*[宽W])?)"
)
_SEPARATE_THICKNESS = re.compile(
    rf"{_PAIR_PATTERN}(?:\s*[,;、]\s*|\s+)(?:厚(?:度)?\s*[:=]?\s*(?P<prefix>{_PAIR_VALUE})|"
    rf"(?P<suffix>{_PAIR_VALUE})\s*厚)(?![\d.])",
    re.I,
)
_PAIR_RE = re.compile(
    rf"{_PAIR_PATTERN}(?:\s*(?:=|{_QUANTITY_LABEL}|共|计)\s*(?P<count>{_COUNT})(?:\s*{_PIECES})?"
    rf"|\s*(?P<pieces>{_COUNT})\s*{_PIECES})?",
    re.I,
)
# 含三维乘号但属于“开槽/沉口/缺口”工艺说明（无 =数量 时跳过，不当作下料板件）
NON_CUT_FEATURE_RE = re.compile(r"(?:开槽|沉口|深槽|凹槽|工艺缝|工艺口|胶缝|缺口|空位|龙骨)")
OPEN_DEEP_RE = re.compile(r"开\s*[^=\n]{0,30}深")

# 常规非下料说明（含乘号但不报漏解析）
IGNORE_STAR_RE = re.compile(
    r"(?:工艺缝|胶缝|空位|龙骨|开槽|凹槽|沉口|\d+\s*宽\s*[*×xX]\s*\d+\s*深|出线|见面\s*\d+|钉\s*\d+\s*[*×xX]\s*\d+)"
)
# 图框内无意义的方位/视图短词（避免覆盖真实部件名）
TRIVIAL_LABELS = {
    "面",
    "底",
    "上",
    "下",
    "左",
    "右",
    "前",
    "后",
    "侧",
    "中",
    "上面",
    "下面",
    "下底",
    "左侧",
    "右侧",
    "中竖",
    "中横",
    "侧视图",
    "正视图",
    "俯视图",
    "平面图",
    "立面图",
    "剖面图",
    "长",
    "宽",
    "厚",
    "高",
    "深",
    "待定",
    "余同",
    "拆单",
    "备料",
}
SHORT_SUBNAMES = (
    "弧板",
    "弧线",
    "内弧枋",
    "外弧枋",
    "弧枋",
    "上弧枋",
    "下弧枋",
    "平板",
    "直板",
    "面板",
    "层板",
    "底板",
    "顶板",
    "侧板",
    "背板",
    "下条",
    "后挡",
    "竖板",
    "横板",
    "封板",
    "上线",
    "下线",
)


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(str.maketrans("–—−﹣", "----"))


def comparison_text(value: str) -> str:
    """只用于规则比较，归一化全半角和空白，展示与导出仍保留原始文本。"""
    return " ".join(normalize_text(value).split())


def parse_valid_date(text: str) -> str:
    for match in DATE_RE.finditer(normalize_text(text)):
        year, m1, d1, m2, d2 = match.groups()
        try:
            return date(int(year), int(m1 or m2), int(d1 or d2)).strftime("%Y%m%d")
        except ValueError:
            continue
    return ""


def extract_part_code(text: str) -> str:
    for m in PART_CODE_RE.finditer(text):
        if not NON_PART_CODE_RE.match(m[1]):
            return m[1]
    return ""


def code_key(code: str) -> str:
    return normalize_text(code).strip().upper().removesuffix("号")


def clean_part_name(name: str) -> str:
    """清理部件名称中残留的孤立「拆单」/「备料」标记与多余分隔符。"""
    s = re.sub(r"拆单", "", name)
    s = re.sub(r"\s+", " ", s).strip(" ，,、:：;；/|-")
    return s


def parse_flags(text: str) -> tuple[list[str], list[str]]:
    pending = [kw for kw in PENDING_KEYWORDS if kw in text]
    typos = [msg for wrong, msg in TYPO_MAP.items() if wrong in text]
    return pending, typos


def numeric_text(value: float) -> str:
    """文字标注的尺寸不受几何坐标取整精度影响。"""
    return f"{value:.6f}".rstrip("0").rstrip(".")


def chinese_number(text: str) -> int:
    if text in CN_NUM_MAP:
        return CN_NUM_MAP[text]
    # “一百二”可能指 102 或 120，仅接受有完整位数标记的表达。
    hundred = re.fullmatch(
        r"([一二两三四五六七八九])百(?:[零〇]([一二三四五六七八九])|([一二三四五六七八九]十[一二三四五六七八九]?))?",
        text,
    )
    if hundred:
        high, ones, tail = hundred.groups()
        return CN_NUM_MAP[high] * 100 + (chinese_number(tail) if tail else CN_NUM_MAP.get(ones, 0))
    if re.fullmatch(r"[一二两三四五六七八九]?十[一二三四五六七八九]?", text):
        high, low = text.split("十")
        return CN_NUM_MAP.get(high, 1) * 10 + CN_NUM_MAP.get(low, 0)
    raise ValueError("数量不明确")


def parse_qty(num_str: str | None, cn_str: str | None) -> tuple[int | float, str]:
    raw = num_str or cn_str
    if not raw:
        return 1, "未写默认1"
    if raw[0] in _CN + "百千万亿":
        qty = chinese_number(raw)
        source = "中文量词"
    else:
        qty = float(raw)
        source = "公式" if num_str else "数字量词"
    if not math.isfinite(qty) or qty <= 0:
        raise ValueError("数量须大于零")
    return (int(qty) if float(qty).is_integer() else qty), source


def dimension_values(raw: list[str], *, default_unit: str = "") -> list[float]:
    units = [re.search(_UNIT, s) for s in raw]
    scales = {"m": 1000, "米": 1000, "cm": 10, "厘米": 10, "公分": 10}
    # 120×60×1.8cm 表示三边共用一个单位。逐边标注时未标的一边仍按毫米处理。
    common = units[-1] if not any(units[:-1]) else None
    dims = []
    for part, unit in zip(raw, units):
        u = unit or common
        value = float(re.search(_VALUE, part.replace(",", ""))[0]) * (
            scales.get(u[0] if u else default_unit, 1)
        )
        if not math.isfinite(value) or value <= 0 or round(value, 6) == 0:
            raise ValueError("尺寸无效")
        dims.append(value)
    return dims


def dimensions(match: re.Match, *, unit: str = "") -> tuple[float, float, float]:
    raw = [match[k].lower() for k in ("first", "second", "third")]
    dims = dimension_values(raw, default_unit=unit)
    # 仅在三轴均明确时重排。常见的长、宽、高等其他标注保持原顺序。
    axes = [re.sub(r"[^长宽厚lwt]", "", re.sub(_UNIT, "", s)) for s in raw]
    axes = [{"长": "l", "宽": "w", "厚": "t"}.get(a, a) for a in axes]
    if set(axes) == {"l", "w", "t"}:
        dims = [dims[axes.index(a)] for a in "lwt"]
    return dims[0], dims[1], dims[2]


def join_thickness(text: str, *, unit: str = "") -> str:
    """只有明确、紧邻的厚度可组成三项规格。末尾的厚度单位不可反推前两项的单位。"""
    if "厚" not in text or FORMULA_RE.search(text):
        return text

    def convert(m):
        try:
            a, b = dimension_values([m[k].lower() for k in ("first", "second")], default_unit=unit)
        except ValueError:
            return m[0]
        return f"{numeric_text(a)}mm×{numeric_text(b)}mm×{m['prefix'] or m['suffix']}"

    return _SEPARATE_THICKNESS.sub(convert, text)


def dimension_pair(line: str, *, unit: str = "") -> dict | None:
    """只提取独立二项标注的数值，不推测第三边、方向或缺省数量。"""
    text = normalize_text(line)
    if FORMULA_RE.search(text) or _SEPARATE_THICKNESS.search(text):
        return None
    matches = list(_PAIR_RE.finditer(text))
    if len(matches) != 1:
        return None
    match = matches[0]
    before, after = text[: match.start()].rstrip(), text[match.end() :].lstrip()
    if (
        before.endswith(("-", "~", "至", "±", "*", "×"))
        or re.search(r"(?<![A-Za-z0-9_-])\d+[, ]+$", text[: match.start()])
        or re.match(rf"(?:{_TIMES}|=|\.\d|[+/,~至±-]\s*\d|数量|件数|qty|quantity)", after, re.I)
    ):
        return None
    try:
        a, b = dimension_values([match[k].lower() for k in ("first", "second")], default_unit=unit)
        qty = parse_qty(match["count"], match["pieces"])[0] if match["count"] or match["pieces"] else ""
    except ValueError:
        return None
    kind = "二项标注"
    note = "尺寸方向及第三边未确认，请核对用途。"
    if re.search(r"\bTV\b|电视机|显示器|冰箱|洗衣机|烤箱|空调|油烟机|洗碗机", text, re.I):
        kind, note = "疑似设备外形", "请对照设备安装图核对外形和预留空间。"
    elif re.search(r"整宽板|备料|开[一二三四五六七八九十两\d]+[块片]|做面板", text):
        kind, note = "备料说明", "请区分毛料与成品，另行核对开料数量、厚度和余量。"
    elif re.search(r"板线|线条|压条|封边条|立板|踢脚|横条|收边", text):
        kind, note = "疑似线条或板件", "可能是截面尺寸，请核查长度、宽度和厚度。"
    return {"类别": kind, "尺寸一(mm)": a, "尺寸二(mm)": b, "标注数量": qty, "处理建议": note}


def is_feature(line: str, match: re.Match) -> bool:
    """识别与某一尺寸直接相邻的加工词，不误删同一行的主板件。"""
    before = line[: match.start()].rstrip(" (,:")
    after = line[match.end() :].lstrip(" ),:")
    return bool(
        re.search(r"(?:开槽|沉口|深槽|凹槽|工艺缝|缺口|开孔|槽口)(?:尺寸)?$", before)
        or re.match(r"(?:的)?(?:沉口|深槽|凹槽|工艺缝|缺口|槽口)", after)
    )


def split_formulas(line: str) -> list[str]:
    """同一行可以出现多个尺寸。保留紧邻的名称，连续裸尺寸共享末尾工艺。"""
    hits = [m for m in FORMULA_RE.finditer(line) if not is_feature(line, m)]
    if len(hits) < 2:
        return [line]
    parts = [line[: hits[0].end()]]
    shared = True
    for prev, cur in zip(hits, hits[1:]):
        gap = line[prev.end() : cur.start()].strip()
        if gap.strip(" ,;、+/"):
            shared = False
            split = max(gap.rfind(mark) for mark in ";,、")
            if split >= 0:
                parts[-1] += " " + gap[:split]
                gap = gap[split + 1 :]
            elif re.search(r"好|榫|隼|开槽|倒角|复尺", gap) and not extract_part_code(gap):
                parts[-1] += " " + gap
                gap = ""
        parts.append((gap.strip(" ,;、+/") + " " + cur[0]).strip())
    tail = line[hits[-1].end() :]
    for idx in range(0 if shared else len(parts) - 1, len(parts)):
        parts[idx] += tail
    return parts


def parse_block_cutlist(raw_text: str, fallback_code: str = "") -> tuple[list[dict], list[str]]:
    """从一段保留换行顺序的文本块中解析拆单公式及疑似漏解析行。"""
    cur_code = ""
    cur_parent_name = ""
    cur_name = ""
    parsed: list[dict] = []
    missed_stars: list[str] = []

    pairs = []
    for line_index, raw in enumerate(raw_text.splitlines()):
        if not raw.strip():
            continue
        normalized = join_thickness(normalize_text(raw.strip()))
        if pairs and re.fullmatch(rf"(?:=|{_QUANTITY_LABEL})\s*{_COUNT}\s*{_PIECES}?", normalized, re.I):
            prev, original, pos = pairs[-1]
            hit = FORMULA_RE.search(prev)
            if hit and hit.end() == len(prev) and not (hit["count"] or hit["pieces"]):
                pairs[-1] = (prev + normalized, original + "\n" + raw.strip(), pos)
                continue
        pairs.extend((piece, raw.strip(), line_index) for piece in split_formulas(normalized))
    lines = [piece for piece, _, _ in pairs]
    i = 0
    while i < len(lines):
        line = lines[i]
        matches = list(FORMULA_RE.finditer(line))
        m = next((hit for hit in matches if not is_feature(line, hit)), None)
        if matches and not m:
            i += 1
            continue
        if m:
            before = line[: m.start()].strip(" ，,、:：;；()（）")
            after = line[m.end() :].strip(" ，,、:：;；")
            has_explicit_qty = bool(m["count"] or m["pieces"])

            # 跳过「板底开250*55*5深的沉口」「开5*5*...槽」等非下料工艺特征
            if not has_explicit_qty and (NON_CUT_FEATURE_RE.search(before) or OPEN_DEEP_RE.search(line)):
                i += 1
                continue

            try:
                # 不把范围上限、带公差的尺寸或分隔有误的末三位截成确定值。
                prefix = line[: m.start()]
                suffix = line[m.end() :].lstrip()
                if (
                    prefix.rstrip().endswith(("-", "~", "至", "±"))
                    or re.search(r"(?<![A-Za-z0-9_-])\d+[, ]+$", prefix)
                    or re.match(
                        r"^(?:=|[*×xX]|\.\d|[+/,~至±-]\s*\d|数量|件数|qty|quantity|共\s*[-?])", suffix, re.I
                    )
                ):
                    raise ValueError("不确定的数量或负尺寸")
                L, W, T = dimensions(m)
                qty_out, qty_src = parse_qty(m["count"], m["pieces"])
                if m["operator"] and re.fullmatch(_TIMES, m["operator"]) and not m["unit"]:
                    qty_src = "第四项作数量(待核)"
                elif not float(qty_out).is_integer():
                    qty_src = "非整数数量(待核)"
            except ValueError:
                missed_stars.append(pairs[i][1])
                i += 1
                continue

            code_in_before = extract_part_code(before)
            if code_in_before:
                if code_in_before != cur_code:
                    cur_name = cur_parent_name = ""
                cur_code = code_in_before
                name_part = clean_part_name(before.replace(code_in_before, ""))
                if name_part and name_part not in TRIVIAL_LABELS:
                    cur_parent_name = name_part
                    cur_name = name_part
            elif before:
                cleaned_before = clean_part_name(before)
                if cleaned_before and cleaned_before not in TRIVIAL_LABELS:
                    if (
                        cur_parent_name
                        and cleaned_before in SHORT_SUBNAMES
                        and cur_parent_name != cleaned_before
                        and not cur_parent_name.startswith(cleaned_before)
                    ):
                        cur_name = f"{cur_parent_name} / {cleaned_before}"
                    else:
                        cur_name = cleaned_before
                        if cleaned_before not in SHORT_SUBNAMES:
                            cur_parent_name = cleaned_before
                elif cleaned_before == "备料" and cur_parent_name:
                    cur_name = f"{cur_parent_name} / 备料"

            extra_notes: list[str] = []
            tail_notes: list[str] = []
            if after:
                extra_notes.append(after)
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if FORMULA_RE.search(nxt) or extract_part_code(nxt):
                    break
                if ANY_MULT_RE.search(nxt) and not IGNORE_STAR_RE.search(nxt):
                    break
                if re.search(r"=\s*\d+\s*(?:个|块|套|组|扇)", nxt):
                    break
                if (
                    j + 1 < len(lines)
                    and FORMULA_RE.search(lines[j + 1])
                    and len(nxt) <= 16
                    and not any(
                        k in nxt
                        for k in (
                            "好",
                            "（",
                            "(",
                            "现场",
                            "拼",
                            "包",
                            "槽",
                            "漆",
                            "纹",
                            "隼",
                            "榫",
                            "倒",
                            "开",
                            "切",
                        )
                    )
                ):
                    break
                if nxt.strip() in TRIVIAL_LABELS:
                    j += 1
                    continue
                extra_notes.append(nxt)
                tail_notes.append(nxt)
                j += 1

            min_dim, max_dim = min(L, W, T), max(L, W, T)
            item_type = "疑似整柜外廓" if (min_dim >= 300.0 and max_dim >= 1000.0) else "板件/线条"

            note_str = " ".join(extra_notes)
            tail_str = " ".join(tail_notes)
            combined_ctx = f"{cur_name} {note_str} {line}"
            pending, typos = parse_flags(combined_ctx)
            flag_str = "；".join(pending + typos)

            parsed.append(
                {
                    "code": cur_code or fallback_code,
                    "name": clean_part_name(cur_name) or cur_name,
                    "L": numeric_text(L),
                    "W": numeric_text(W),
                    "T": numeric_text(T),
                    "qty": qty_out,
                    "qty_src": qty_src,
                    "item_type": item_type,
                    "note": note_str,
                    "tail_note": tail_str,
                    "raw": pairs[i][1],
                    "line_index": pairs[i][2],
                    "flags": flag_str,
                    "pending": pending,
                    "typos": typos,
                }
            )
            i = j
            continue

        if ANY_MULT_RE.search(line) and not IGNORE_STAR_RE.search(line):
            missed_stars.append(pairs[i][1])

        code_here = extract_part_code(line)
        if code_here:
            cur_code = code_here
            rest = clean_part_name(line.replace(code_here, ""))
            cur_parent_name = rest if rest and rest not in TRIVIAL_LABELS else ""
            cur_name = cur_parent_name
        elif re.search(r"=\s*\d+\s*(?:个|块|套|组|扇)", line):
            cl = clean_part_name(line)
            cur_parent_name = cl
            cur_name = cl
        elif len(line) <= 22 and line not in TRIVIAL_LABELS and not line.startswith(("(", "（")):
            cl = clean_part_name(line)
            if cl and cl not in TRIVIAL_LABELS:
                cur_parent_name = cl
                cur_name = cl
        i += 1

    return parsed, missed_stars
