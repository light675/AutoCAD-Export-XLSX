# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""将 DXF 的拆单、加工轮廓、图纸目录和材料标注导出为 UTF-8 BOM CSV。"""

from __future__ import annotations

import csv
import math
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from drawing.cabinet.checks import Report as CabinetReport

from cad_tables import (
    INDEX_COLUMNS,
    MATERIAL_COLUMNS,
    REFERENCE_COLUMNS,
    TEXT_COLUMNS,
    extract_tables,
    text_record,
)
from cutlist_parser import (
    FORMULA_RE,
    NON_PART_CODE_RE,
    PART_CODE_RE,
    code_key,
    dimension_pair,
    normalize_text,
    parse_block_cutlist,
    parse_flags,
    parse_valid_date,
)
from drawing.reports import EXTRA_REPORTS
from dxf_reader import (
    FRAME_LAYERS,
    PROCESS_LAYERS,
    BlockInfo,
    Drawing,
    NativeTable,
    PolyShape,
    TextItem,
    read_dxf_safely,
    scan_layout,
)

ROUND_DIGITS = 1
# 标题栏（下单日期、产品名称、客户姓名）相对 PH-图框内框顶边 max_y 的搜索比例
HEADER_ABOVE_RATIO = 0.28  # 向上搜索最大比例（相对图框高度）
HEADER_INSIDE_TOP_RATIO = 0.12  # 兼容标题栏略微落在内框顶边内的情况
HEADER_X_MARGIN_RATIO = 0.04  # 水平方向容差比例

# PH-部件拆单 框外近邻文字兜底规则（收紧以防把大段拆单说明错挂到单个矩形框）
NEARBY_TEXT_MAX = 80.0
NEARBY_MAX_TEXT_LEN = 32
NEARBY_MAX_NEWLINES = 1

# 汇总参考框判定阈值（如全屋地脚线/天花线总表，存在专框详图时避免覆盖）
SUMMARY_FRAME_MIN_ROWS = 15
SUMMARY_FRAME_MIN_CODES = 10

# 加工工艺标签识别关键词
PROCESS_TAGS = (
    "背板槽",
    "灯带",
    "开槽",
    "倒圆角",
    "倒5mm圆角",
    "活板孔",
    "托底轨",
    "导轨板",
    "带锁",
    "感应开关",
    "翘板开关",
    "翘板开光",
    "走线槽",
    "一面好",
    "双面好",
    "三面好",
    "四面好",
    "备用层板",
    "固定层板",
)
# 图号正则（EL-12-02、DD-01-01、DT-01-02）
SHEET_CODE_RE = re.compile(r"(?<![A-Za-z0-9])((?:EL|DD|DT)-\d{2}(?:-\d{2})?)(?![A-Za-z0-9])", re.IGNORECASE)
HEADER_STATIC_WORDS = {
    "产品名称",
    "规格尺寸",
    "下单日期",
    "客户姓名",
    "页码",
    "客户名称",
    "客户",
    "项目名称",
    "工程名称",
    "下单时间",
    "日期",
}


@dataclass
class FrameInfo:
    frame_id: str
    shape: PolyShape
    order_date: str = ""
    product_note: str = ""
    client_name: str = ""
    titles: list[str] = field(default_factory=list)
    texts: list[TextItem] = field(default_factory=list)
    is_summary_frame: bool = False


def point_in_poly(x: float, y: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y):
            x_intersect = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_intersect:
                inside = not inside
        j = i
    return inside


def point_in_shape(x: float, y: float, shape: PolyShape) -> bool:
    min_x, min_y, max_x, max_y = shape.bbox
    if not (min_x <= x <= max_x and min_y <= y <= max_y):
        return False
    if point_in_poly(x, y, shape.pts):
        return True
    # 射线法通常不包含上、右边界。贴在边框线上的标注仍属于本图框。
    for i, (ax, ay) in enumerate(shape.pts):
        bx, by = shape.pts[i - 1]
        if min(ax, bx) <= x <= max(ax, bx) and min(ay, by) <= y <= max(ay, by):
            if math.isclose((x - ax) * (by - ay), (y - ay) * (bx - ax), abs_tol=1e-8):
                return True
    return False


def point_in_bbox_margin(
    x: float, y: float, bbox: tuple[float, float, float, float], mx: float, my: float
) -> bool:
    min_x, min_y, max_x, max_y = bbox
    return (min_x - mx) <= x <= (max_x + mx) and (min_y - my) <= y <= (max_y + my)


def dist_point_to_bbox(x: float, y: float, bbox: tuple[float, float, float, float]) -> float:
    min_x, min_y, max_x, max_y = bbox
    dx = max(min_x - x, 0.0, x - max_x)
    dy = max(min_y - y, 0.0, y - max_y)
    return math.hypot(dx, dy)


def find_enclosing_frame(
    x: float, y: float, frames_asc: list[FrameInfo], margin_ratio: float = 0.0
) -> FrameInfo | None:
    """frames_asc 已按面积升序排列，优先匹配最小外包图框；可选支持外扩容差匹配边沿标题块。"""
    for fr in frames_asc:
        if point_in_shape(x, y, fr.shape):
            return fr
    if margin_ratio > 0.0:
        for fr in frames_asc:
            mx = fr.shape.width * margin_ratio
            my = fr.shape.height * margin_ratio
            if point_in_bbox_margin(x, y, fr.shape.bbox, mx, my):
                return fr
    return None


def find_right_neighbor_text(
    label_item: TextItem,
    candidates: list[TextItem],
    max_dx: float,
    max_dy: float,
    exclude_set: set[str],
) -> str:
    """寻找位于表头标签（如『产品名称』『客户姓名』）右侧同一行、且在下一个表头词之前的单元格值。"""
    # 若右侧同一行先遇到下一个固定表头词（如 客户姓名/下单日期/页码），则以此作为右边界，防止跨空格误吸
    right_limit = label_item.x + max_dx
    for cand in candidates:
        txt = cand.text.strip()
        dx = cand.x - label_item.x
        dy = abs(cand.y - label_item.y)
        if dx > 0 and dy <= max_dy and (txt in HEADER_STATIC_WORDS or txt in exclude_set):
            right_limit = min(right_limit, cand.x)

    best = None
    best_dx = float("inf")
    for cand in candidates:
        txt = cand.text.strip()
        if not txt or txt in exclude_set or txt in HEADER_STATIC_WORDS:
            continue
        if parse_valid_date(txt):
            continue
        if "第" in txt and "页" in txt:
            continue
        dx = cand.x - label_item.x
        dy = abs(cand.y - label_item.y)
        if dx > 0 and cand.x < right_limit and dy <= max_dy:
            if dx < best_dx:
                best_dx = dx
                best = txt
    return best or ""


def header_value(labels: tuple[str, ...], band: list[TextItem], max_dx: float, height: float) -> str:
    for label in labels:
        for item in band:
            match = re.fullmatch(re.escape(label) + r"\s*[:：]?\s*([^\n]*)", item.text.strip())
            if not match:
                continue
            value = match[1] or find_right_neighbor_text(
                item,
                band,
                max_dx=max_dx,
                max_dy=max(height * 0.04, item.height * 1.5),
                exclude_set=set(),
            )
            if value:
                return value.replace("\n", " ")
    return ""


def extract_frame_header_metadata(frames_asc: list[FrameInfo], all_texts: list[TextItem]) -> None:
    """
    自动从每个 PH-图框内框 正上方的标题栏读取：
      - 下单日期（YYYYMMDD）
      - 产品名称/总要求（如「所有材料均要浅色」）
      - 客户姓名（如「示例客户」）
    同时避免把图框正上方隔壁图框内的底边文字误吸进来。
    """
    for fr in frames_asc:
        min_x, min_y, max_x, max_y = fr.shape.bbox
        axes = fr.shape.axes
        if axes:
            a, b, c, d = axes
            xs = [a * x + b * y for x, y in fr.shape.pts]
            ys = [c * x + d * y for x, y in fr.shape.pts]
            min_x, min_y, max_x, max_y = min(xs), min(ys), max(xs), max(ys)
        w, h = max_x - min_x, max_y - min_y
        x_lo = min_x - w * HEADER_X_MARGIN_RATIO
        x_hi = max_x + w * HEADER_X_MARGIN_RATIO
        y_lo = max_y - h * HEADER_INSIDE_TOP_RATIO
        y_hi = max_y + h * HEADER_ABOVE_RATIO

        band: list[TextItem] = []
        for ti in all_texts:
            tx, ty = (a * ti.x + b * ti.y, c * ti.x + d * ti.y) if axes else (ti.x, ti.y)
            if not (x_lo <= tx <= x_hi and y_lo <= ty <= y_hi):
                continue
            # 若该文字严格落在其他更上方的图框内部，则跳过，避免误吸隔壁图框底边文字
            owner = find_enclosing_frame(ti.x, ti.y, frames_asc)
            if owner is not None and owner is not fr:
                continue
            band.append(replace(ti, x=tx, y=ty) if axes else ti)
        if not band:
            continue

        # 1) 下单日期：优先找「下单日期」标签右侧最近的合法日期，其次取标题带内距顶边最近的合法日期
        date_labels = [ti for ti in band if re.match(r"^(下单日期|下单时间|日期)", ti.text.strip())]
        found_date = ""
        if date_labels:
            # 若存在多个标签，优先取离本图框 max_y 最近的那个
            date_labels.sort(key=lambda t: abs(t.y - max_y))
            dl = date_labels[0]
            # 先看标签本身是否就带着日期
            found_date = parse_valid_date(dl.text)
            if not found_date:
                right_candidates = sorted(
                    [ti for ti in band if ti.x > dl.x and abs(ti.y - dl.y) <= max(h * 0.08, dl.height * 2.5)],
                    key=lambda t: t.x - dl.x,
                )
                for rc in right_candidates:
                    d_str = parse_valid_date(rc.text)
                    if d_str:
                        found_date = d_str
                        break

        if not found_date:
            # 兜底：在 y >= max_y - 0.03*h 的狭长表头带内直接搜索孤立日期文本
            date_hits = []
            for ti in band:
                if ti.y < max_y - h * 0.03:
                    continue
                d_str = parse_valid_date(ti.text)
                if d_str:
                    # 偏好纯日期且距离 max_y 近的文本
                    is_pure = 0 if len(ti.text.strip()) <= 12 else 1
                    date_hits.append((is_pure, abs(ti.y - max_y), d_str))
            if date_hits:
                date_hits.sort()
                found_date = date_hits[0][2]

        fr.order_date = found_date

        band.sort(key=lambda t: abs(t.y - max_y))
        fr.product_note = header_value(("产品名称", "项目名称", "工程名称"), band, w * 0.45, h)
        fr.client_name = header_value(("客户姓名", "客户名称", "客户"), band, w * 0.25, h)


def fmt_num(val: float) -> str:
    r = round(val, ROUND_DIGITS)
    if float(r).is_integer():
        return str(int(r))
    return f"{r:.{ROUND_DIGITS}f}".rstrip("0").rstrip(".")


def cluster_single_line_texts(texts: list[TextItem]) -> list[list[TextItem]]:
    """将同一个图框里彼此靠近的单行 TEXT 聚成垂直文本块，保留从上到下的阅读顺序。"""
    if not texts:
        return []
    ordered = sorted(texts, key=lambda t: (-t.y, t.x))
    stacks: list[list[TextItem]] = []
    for item in ordered:
        best_idx = -1
        best_score = float("inf")
        for idx, stack in enumerate(stacks):
            last = stack[-1]
            h = max(last.height, item.height, 1.0)
            y_gap = last.y - item.y
            if y_gap < -h * 0.6 or y_gap > h * 3.0:
                continue
            dx = abs(item.x - last.x)
            if dx <= h * 4.5:
                score = y_gap + dx * 0.5
                if score < best_score:
                    best_score = score
                    best_idx = idx
        if best_idx >= 0:
            stacks[best_idx].append(item)
        else:
            stacks.append([item])

    return stacks


def extract_blocks_summary(
    blocks: list[BlockInfo], frames_asc: list[FrameInfo]
) -> tuple[list[dict], list[dict]]:
    """
    解析 INSERT 块属性：
      - 材料标注跨图层自动合并数量，并保留「出现图层」列
      - 同时用块插入点及属性文本坐标（含 5% 边距容差）把图号/大样标题挂回所属图框
    """
    mat_counts = Counter()
    mat_layers: dict[tuple[str, ...], set[str]] = defaultdict(set)
    mat_code_to_names: dict[str, set[str]] = defaultdict(set)
    mat_name_to_codes: dict[str, set[str]] = defaultdict(set)
    other_counter = Counter()

    for block in blocks:
        bname, layer = block.name, block.layer
        if layer == "PH-页码编号" or bname == "A$C1D996BF6":
            continue
        attrs, attr_pts = block.attrs, block.points
        if bname == "dop_材料标注":
            cat = attrs.get("NUM1", "")
            seq = attrs.get("NUM2", "")
            mname = attrs.get("NUM3", "")
            code = f"{cat}-{seq}" if cat and seq else (cat or seq)
            if code and mname:
                mat_code_to_names[code].add(mname)
                mat_name_to_codes[mname].add(code)
            key = ("材料标注", bname, code, mname)
            mat_counts[key] += 1
            mat_layers[key].add(layer)
            continue

        if bname == "dop_门表索引号":
            code = attrs.get("NUM2", "")
            sub = attrs.get("NUM1", "")
            label = f"{code}-{sub}" if code and sub else (code or sub)
            other_counter[("门表索引", bname, layer, label, "", "")] += 1
            continue

        if bname == "dop_地坪标高":
            other_counter[("地坪标高", bname, layer, "", attrs.get("NUM", ""), "")] += 1
            continue

        if bname == "dop_立面标高1":
            other_counter[("立面标高", bname, layer, "", attrs.get("1", ""), "")] += 1
            continue

        if bname == "dop_壁灯":
            other_counter[("灯具符号", bname, layer, "", "壁灯", "")] += 1
            continue

        if bname.startswith("*U") and attrs:
            vals = list(attrs.values())
            title_val = attrs.get("立面图", "") or attrs.get("图名", "")
            scale_val = attrs.get("Scale:1:30", "") or next((v for v in vals if "Scale:" in v), "")
            idx_a = attrs.get("A", "")
            num2 = attrs.get("NUM2", "") or attrs.get("XX-XX-XX", "") or attrs.get("图号", "")
            num1 = attrs.get("NUM1", "") or attrs.get("1", "")

            if title_val or num2:
                tag_str = ""
                if title_val:
                    tag_code = f"#{idx_a}" if idx_a else ""
                    tag_str = f"{title_val}{(' ' + tag_code) if tag_code else ''}"
                    other_counter[("图名/大样标题", bname, layer, tag_code, title_val, scale_val)] += 1
                else:
                    tag_str = f"{num2}-{num1}" if num1 else num2
                    other_counter[("立面/节点索引", bname, layer, tag_str, "", "")] += 1

                # 同时用插入点和属性文字坐标（带 5% 边距）匹配所属图框
                matched_fr = None
                for ax, ay in attr_pts:
                    matched_fr = find_enclosing_frame(ax, ay, frames_asc, margin_ratio=0.05)
                    if matched_fr:
                        break
                if matched_fr and tag_str:
                    matched_fr.titles.append(tag_str)
                continue

            joined = " | ".join(f"{k}={v}" for k, v in sorted(attrs.items()))
            other_counter[("其他动态块", bname, layer, "", joined, "")] += 1
            continue

        if attrs:
            joined = " | ".join(f"{k}={v}" for k, v in sorted(attrs.items()))
            other_counter[("其他带属性块", bname, layer, "", joined, "")] += 1

    rows = []
    for (cat, bname, code, mname), qty in sorted(mat_counts.items()):
        rows.append(
            {
                "类别": cat,
                "图块名": bname,
                "出现图层": "、".join(sorted(mat_layers[(cat, bname, code, mname)])),
                "编码/索引": code,
                "名称/值": mname,
                "比例/附加信息": "",
                "数量": qty,
            }
        )
    for (cat, bname, layer, code, name_val, extra), qty in sorted(other_counter.items()):
        rows.append(
            {
                "类别": cat,
                "图块名": bname,
                "出现图层": layer,
                "编码/索引": code,
                "名称/值": name_val,
                "比例/附加信息": extra,
                "数量": qty,
            }
        )

    mat_anomalies = []
    for code, names in sorted(mat_code_to_names.items()):
        if len(names) > 1:
            mat_anomalies.append(
                {
                    "级别": "高-材料编码撞车",
                    "问题类型": "同码不同名",
                    "来源表": "4_材料与索引汇总",
                    "对象/编号": code,
                    "详细说明": f"编码 {code} 同时对应多个名称：{sorted(names)}",
                    "关联图框Handle": "",
                    "中心X": "",
                    "中心Y": "",
                    "原始内容": " / ".join(sorted(names)),
                }
            )
    for mname, codes in sorted(mat_name_to_codes.items()):
        if len(codes) > 1:
            mat_anomalies.append(
                {
                    "级别": "中-材料命名不统一",
                    "问题类型": "同名不同码",
                    "来源表": "4_材料与索引汇总",
                    "对象/编号": mname,
                    "详细说明": f"材料「{mname}」对应了多个编码：{sorted(codes)}",
                    "关联图框Handle": "",
                    "中心X": "",
                    "中心Y": "",
                    "原始内容": " / ".join(sorted(codes)),
                }
            )

    return rows, mat_anomalies


def attach_titles_from_frame_texts(frames_asc: list[FrameInfo]) -> None:
    """补充从图框内部普通文字里抓取 EL-xx-xx / DD-xx / DT-xx 图号。"""
    for fr in frames_asc:
        for ti in fr.texts:
            for m in SHEET_CODE_RE.finditer(ti.text):
                fr.titles.append(m.group(1).upper())
        fr.titles = sorted(set(fr.titles))


def extract_process_tags(text: str) -> str:
    hits = [tag for tag in PROCESS_TAGS if tag in text]
    return "、".join(hits)


def is_valid_nearby_label(ti: TextItem) -> bool:
    txt = ti.text.strip()
    if not txt:
        return False
    if len(txt) > NEARBY_MAX_TEXT_LEN:
        return False
    if txt.count("\n") > NEARBY_MAX_NEWLINES:
        return False
    if "拆单" in txt or FORMULA_RE.search(txt):
        return False
    if txt in HEADER_STATIC_WORDS or parse_valid_date(txt):
        return False
    return True


@dataclass
class ExportTables:
    native_tables: list[NativeTable] = field(default_factory=list)
    latest: list[dict] = field(default_factory=list)
    full: list[dict] = field(default_factory=list)
    parts: list[dict] = field(default_factory=list)
    blocks: list[dict] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    index: list[dict] = field(default_factory=list)
    materials: list[dict] = field(default_factory=list)
    references: list[dict] = field(default_factory=list)
    texts: list[dict] = field(default_factory=list)
    pairs: list[dict] = field(default_factory=list)
    ocr_pages: list[dict] = field(default_factory=list)
    ocr_lines: list[dict] = field(default_factory=list)
    ocr_cells: list[dict] = field(default_factory=list)
    panels: list[dict] = field(default_factory=list)
    geometry: list[dict] = field(default_factory=list)
    contacts: list[dict] = field(default_factory=list)
    geometry_notes: list[dict] = field(default_factory=list)
    cabinet: CabinetReport | None = None

    @property
    def outside(self):
        return [r for r in self.full if r["版本状态"] == "框外候选(未计入)"]


def add_issue(issues, level, reason, description, *, layout="", handle="", obj="", point=None, raw=""):
    issues.append(
        {
            "级别": level,
            "问题类型": reason,
            "来源表": "图纸扫描",
            "对象/编号": obj,
            "详细说明": description,
            "关联图框Handle": handle,
            "布局": layout,
            "中心X": fmt_num(point[0]) if point else "",
            "中心Y": fmt_num(point[1]) if point else "",
            "原始内容": raw,
        }
    )


def text_blocks(texts: list[TextItem]):
    # 图块内的标号和文字仅在同一块实例里聚类，防止串到邻近图例。
    singles = defaultdict(list)
    for t in sorted(texts, key=lambda t: (-t.y, t.x)):
        if t.is_mtext or "\n" in t.text:
            yield [t], t.text
        else:
            singles[t.handle.rpartition("/")[0]].append(t)
    for items in singles.values():
        for stack in cluster_single_line_texts(items):
            yield stack, "\n".join(t.text for t in stack)


def collect_cuts(drawing: Drawing, frames: list[FrameInfo], tables: ExportTables, extra) -> None:
    unframed = []
    grouped = defaultdict(list)
    for t in extra.text_items:
        frame = find_enclosing_frame(t.x, t.y, frames)
        if frame:
            frame.texts.append(t)
        elif t.source != "块内文字" or FORMULA_RE.search(normalize_text(t.text)):
            unframed.append(t)
    attach_titles_from_frame_texts(frames)
    shorthand = 0
    for frame in [*frames, None]:
        texts = frame.texts if frame else unframed
        codes = (
            {
                m[1]
                for t in texts
                for m in PART_CODE_RE.finditer(FORMULA_RE.sub(" ", normalize_text(t.text)))
                if not NON_PART_CODE_RE.match(m[1])
            }
            if frame
            else set()
        )
        fallback = next(iter(codes)) if len(codes) == 1 else ""
        for stack, block in text_blocks(texts):
            anchor = stack[0]
            if frame:
                shorthand += block.count("隼")
            items, missed = parse_block_cutlist(block, fallback)
            missed_origins = defaultdict(list)
            if missed:
                for text in reversed(stack):
                    missed_origins[text.text.strip()].append(text)
            for line in missed:
                origin = missed_origins[line].pop() if missed_origins[line] else anchor
                pair = dimension_pair(line)
                if pair:
                    tables.pairs.append(
                        {
                            **pair,
                            "原始标注": line,
                            "布局": drawing.layout,
                            "图层": origin.layer,
                            "图框ID": frame.frame_id if frame else "",
                            "文字Handle": origin.handle,
                            "X": fmt_num(origin.x),
                            "Y": fmt_num(origin.y),
                        }
                    )
                add_issue(
                    tables.issues,
                    "中-二项尺寸" if pair else "中-疑似漏解析",
                    pair["类别"] if pair else "含乘号未识别",
                    pair["处理建议"] + "见「二项尺寸核对」，未计价。"
                    if pair
                    else "核对长、宽、厚和数量。未将本行计入报价。",
                    layout=drawing.layout,
                    handle=frame.shape.handle if frame else origin.handle,
                    obj=frame.frame_id if frame else "框外",
                    point=(origin.x, origin.y),
                    raw=line,
                )
            for item in items:
                origin = stack[item["line_index"]] if len(stack) > 1 else anchor
                grouped[frame.frame_id if frame else ""].append((origin, item))

    for anchor, item in extra.cuts:
        frame = find_enclosing_frame(anchor.x, anchor.y, frames)
        pending, typos = parse_flags(item["raw"])
        item.update(pending=pending, typos=typos, flags="；".join(pending + typos))
        item["structured"] = True
        grouped[frame.frame_id if frame else ""].append((anchor, item))
    for anchor, raw in extra.rejected:
        add_issue(
            tables.issues,
            "中-疑似漏解析",
            "尺寸表字段缺失或无效",
            "核对表头、单位、尺寸和数量。未将本行计入报价。",
            layout=drawing.layout,
            handle=anchor.handle,
            point=(anchor.x, anchor.y),
            raw=raw,
        )

    if shorthand:
        add_issue(
            tables.issues,
            "提示-习惯简写",
            "工厂简写汇总",
            f"框内文字共出现「隼」{shorthand} 次，请核对是否指「榫」。",
            layout=drawing.layout,
        )
    missing_dates = []
    for fr in [*frames, None]:
        entries = grouped[fr.frame_id if fr else ""]
        if fr:
            if entries and not fr.order_date and not all(it.get("date") for _, it in entries):
                missing_dates.append(fr.frame_id)
            codes = {code_key(it["code"]) for _, it in entries if it["code"]}
            fr.is_summary_frame = (
                len(entries) >= SUMMARY_FRAME_MIN_ROWS and len(codes) >= SUMMARY_FRAME_MIN_CODES
            )
        for anchor, it in entries:
            cx, cy = fr.shape.center if fr else (anchor.x, anchor.y)
            frame_id = fr.frame_id if fr else f"{drawing.layout}-{it.get('group', anchor.handle)}"
            tables.full.append(
                {
                    "下单日期": it.get("date") or (fr.order_date if fr else ""),
                    "版本状态": "",
                    "客户姓名": it.get("client") or (fr.client_name if fr else ""),
                    "产品名称/总要求": fr.product_note if fr else "",
                    "图框ID": frame_id,
                    "图框Handle": fr.shape.handle if fr else "",
                    "图框宽": fmt_num(fr.shape.width) if fr else "",
                    "图框高": fmt_num(fr.shape.height) if fr else "",
                    "所属图号/标题": " | ".join(fr.titles) if fr else "",
                    "是否汇总框": "是" if fr and fr.is_summary_frame else "否",
                    "图框中心X": fmt_num(cx),
                    "图框中心Y": fmt_num(cy),
                    "类别": it["item_type"],
                    "部件编号": it["code"],
                    "部件名称": it["name"],
                    "长(mm)": it["L"],
                    "宽(mm)": it["W"],
                    "厚(mm)": it["T"],
                    "数量": it["qty"],
                    "数量来源": it["qty_src"],
                    "备注/工艺": it["note"],
                    "原始行": it["raw"],
                    "疑似待复核/提示": it["flags"],
                    "布局": drawing.layout,
                    "文字图层": anchor.layer,
                    "文字Handle": anchor.handle,
                    "识别来源": {"块属性表": "属性字段", "原生表格": "原生表格"}.get(anchor.source, "表格字段")
                    if it.get("structured")
                    else (anchor.source if fr else "框外" + anchor.source),
                    "_pending": it["pending"],
                    "_typos": it["typos"],
                    "_tail_note": it["tail_note"],
                    "_outside": not fr and not it.get("structured"),
                }
            )
    if missing_dates:
        add_issue(
            tables.issues,
            "低-缺少下单日期",
            "标题栏日期未识别",
            "请检查日期或标题栏位置。" + "、".join(missing_dates[:20]),
            layout=drawing.layout,
            obj=f"{len(missing_dates)} 个图框",
        )


def select_latest(tables: ExportTables):
    """只比较同一客户、同一部件的版本。保留所有候选及其图框供回查。"""
    by_code = defaultdict(list)
    has_primary = any(not r["_outside"] for r in tables.full)
    for r in tables.full:
        if r["_outside"]:
            r["版本状态"] = "框外候选(未计入)" if has_primary else "无图框保留(待核)"
        elif not r["部件编号"]:
            r["版本状态"] = "无编号保留(按日期人工核)"
        else:
            by_code[r["客户姓名"], code_key(r["部件编号"])].append(r)
    outside_count = len(tables.outside)
    if outside_count:
        add_issue(
            tables.issues,
            "中-框外候选",
            "未归入图框的尺寸",
            f"全量表保留了 {outside_count} 条框外候选，请核对是否属于草稿或漏框。未计入报价。",
        )
    elif not has_primary and tables.full:
        add_issue(
            tables.issues,
            "中-无图框",
            "未识别拆单图框",
            "已按文字提取。请核对版本、数量及图层，或用 --frame-layer 指定图框。",
        )

    for rows in by_code.values():
        detail = [r for r in rows if r["是否汇总框"] == "否"]
        if detail:
            for r in rows:
                if r["是否汇总框"] == "是":
                    r["版本状态"] = "汇总表参考(已由专框替代)"
        candidates = detail or rows
        latest_date = max(r["下单日期"] for r in candidates)
        newest = [r for r in candidates if r["下单日期"] == latest_date]
        older = [r for r in candidates if r["下单日期"] != latest_date]
        for r in older:
            r["版本状态"] = f"历史旧版(已被{latest_date}替代)" if r["下单日期"] else "日期不明(待核)"
        first = newest[0]
        source = dict(
            obj=first["部件编号"],
            layout=first["布局"],
            handle=first["图框Handle"],
            point=(float(first["图框中心X"]), float(first["图框中心Y"])),
        )
        if older:
            dates = "、".join(sorted({r["下单日期"] or "无日期" for r in older}))
            add_issue(
                tables.issues,
                "提示-已被新版日期替代",
                "跨日期自动取新",
                f"采用 {latest_date}，全量表保留 {len(older)} 条其他日期记录（{dates}）。",
                **source,
            )

        # 不同工艺、名称、复核提示的同尺寸板件不可自动消重。保留同一框里的重复件。
        signatures = defaultdict(list)
        for r in newest:
            signatures[r["图框ID"]].append(
                tuple(
                    str(r[k])
                    for k in (
                        "部件名称",
                        "长(mm)",
                        "宽(mm)",
                        "厚(mm)",
                        "数量",
                        "数量来源",
                        "备注/工艺",
                        "疑似待复核/提示",
                        "产品名称/总要求",
                    )
                )
            )
        unique = {tuple(sorted(specs)) for specs in signatures.values()}
        if len(signatures) > 1 and any(not r["图框Handle"] for r in newest):
            for r in newest:
                r["版本状态"] = "同编号跨表或块实例(待核)"
            add_issue(
                tables.issues,
                "中-核对用量",
                "同编号跨表或块实例",
                "保留各来源的记录，请确认是否重复。",
                raw="、".join(signatures),
                **source,
            )
        elif len(unique) > 1:
            for r in newest:
                r["版本状态"] = "同日多框冲突(待核)" if latest_date else "无日期多框冲突(待核)"
            add_issue(
                tables.issues,
                "高-同日多框冲突",
                "同编号尺寸或工艺不一",
                f"{latest_date or '无日期'} 有 {len(signatures)} 个图框内容不同，请选定版本。",
                raw="、".join(signatures),
                **source,
            )
        elif len(signatures) > 1 and latest_date:
            for r in newest:
                r["版本状态"] = (
                    "最新定稿(已去重重复框)" if r["图框ID"] == first["图框ID"] else "同日重复框(已去重)"
                )
            add_issue(
                tables.issues,
                "提示-已自动去重",
                "同日完全重复图框",
                f"保留 {first['图框ID']}，其余 {len(signatures) - 1} 个重复框仅在全量表显示。",
                **source,
            )
        else:
            for r in newest:
                r["版本状态"] = "最新定稿" if latest_date else "无日期保留(待核)"

    tables.latest = [
        r
        for r in tables.full
        if not r["版本状态"].startswith(("汇总表参考", "历史旧版", "同日重复框", "框外候选"))
    ]
    seen_typos = set()
    latest_rows, anomalies = tables.latest, tables.issues
    # 针对「最新定稿表」里的有效条目输出待复尺/错别字/缺省数量/整柜外廓提醒（避免旧版噪音刷屏）
    for r in latest_rows:
        raw_with_tail = f"{r['原始行']} {r['_tail_note']}".strip()
        if r["_pending"]:
            anomalies.append(
                {
                    "级别": "中-待确认/复尺",
                    "问题类型": "待办或预长提示(最新表)",
                    "来源表": "1_最新定稿下料表",
                    "对象/编号": r["部件编号"] or r["部件名称"],
                    "详细说明": f"[{r['下单日期'] or '无日期'}] 命中关键词：{','.join(r['_pending'])}",
                    "关联图框Handle": r["图框Handle"],
                    "布局": r["布局"],
                    "中心X": r["图框中心X"],
                    "中心Y": r["图框中心Y"],
                    "原始内容": raw_with_tail,
                }
            )
        if r["_typos"]:
            typo_key = (r["图框Handle"], r["部件编号"] or r["部件名称"], "；".join(r["_typos"]))
            if typo_key not in seen_typos:
                seen_typos.add(typo_key)
                anomalies.append(
                    {
                        "级别": "低-错别字提醒",
                        "问题类型": "文字勘误",
                        "来源表": "1_最新定稿下料表",
                        "对象/编号": r["部件编号"] or r["部件名称"],
                        "详细说明": "；".join(r["_typos"]),
                        "关联图框Handle": r["图框Handle"],
                        "布局": r["布局"],
                        "中心X": r["图框中心X"],
                        "中心Y": r["图框中心Y"],
                        "原始内容": f"{r['部件名称']} | {raw_with_tail}",
                    }
                )
        if r["数量来源"] == "未写默认1" or "待核" in r["数量来源"]:
            anomalies.append(
                {
                    "级别": "低-核对数量",
                    "问题类型": "数量需确认",
                    "来源表": "1_最新定稿下料表",
                    "对象/编号": r["部件编号"] or r["部件名称"],
                    "详细说明": f"数量来源为「{r['数量来源']}」，请人工确认。",
                    "关联图框Handle": r["图框Handle"],
                    "布局": r["布局"],
                    "中心X": r["图框中心X"],
                    "中心Y": r["图框中心Y"],
                    "原始内容": r["原始行"],
                }
            )
        if r["类别"] == "疑似整柜外廓":
            anomalies.append(
                {
                    "级别": "中-避免误加",
                    "问题类型": "疑似整柜外廓尺寸",
                    "来源表": "1_最新定稿下料表",
                    "对象/编号": r["部件编号"] or r["部件名称"],
                    "详细说明": f"三边均偏大 ({r['长(mm)']}*{r['宽(mm)']}*{r['厚(mm)']})，可能为整柜总体尺寸而非单块下料板",
                    "关联图框Handle": r["图框Handle"],
                    "布局": r["布局"],
                    "中心X": r["图框中心X"],
                    "中心Y": r["图框中心Y"],
                    "原始内容": r["原始行"],
                }
            )


def collect_parts(drawing: Drawing, frames_asc: list[FrameInfo]):
    part_shapes = drawing.parts
    if not part_shapes:
        return []
    # 其它实例的文字（例如开关符号）可能恰与板件叠放，不能作为加工备注。
    parents = {shape.handle.rpartition("/")[0] for shape in part_shapes}
    all_texts = [t for t in drawing.texts if t.source == "文字" or t.handle.rpartition("/")[0] in parents]

    def can_label(text, shape):
        return text.source == "文字" or text.handle.rpartition("/")[0] == shape.handle.rpartition("/")[0]

    # 一个标注只归入最小包围轮廓，避免嵌套板件重复引用同一工艺。
    part_inside_map: dict[int, list[TextItem]] = defaultdict(list)
    claimed_text_idx: set[int] = set()
    part_shapes_asc = sorted(part_shapes, key=lambda s: s.area)

    for tidx, ti in enumerate(all_texts):
        for pidx, ps in enumerate(part_shapes_asc):
            if point_in_shape(ti.x, ti.y, ps) and can_label(ti, ps):
                part_inside_map[pidx].append(ti)
                claimed_text_idx.add(tidx)
                break

    unclaimed_texts = [
        ti for tidx, ti in enumerate(all_texts) if tidx not in claimed_text_idx and is_valid_nearby_label(ti)
    ]

    grouped_parts: dict[tuple, dict] = {}
    for pidx, ps in enumerate(part_shapes_asc):
        cx, cy = ps.center
        fr = find_enclosing_frame(cx, cy, frames_asc)
        fr_handle = fr.shape.handle if fr else ""
        fr_date = fr.order_date if fr else ""
        fr_title = " | ".join(fr.titles) if fr else ""

        matched_items = part_inside_map.get(pidx, [])
        if matched_items:
            note_src = "框内"
        else:
            nearest = []
            for ti in unclaimed_texts:
                d = dist_point_to_bbox(ti.x, ti.y, ps.bbox)
                if d <= NEARBY_TEXT_MAX and can_label(ti, ps):
                    nearest.append((d, ti))
            if nearest:
                nearest.sort(key=lambda x: x[0])
                min_d = nearest[0][0]
                matched_items = [ti for d, ti in nearest if d <= min_d + max(ti.height * 2.0, 20.0)][:2]
                note_src = f"框外近邻({int(round(min_d))}mm)"
            else:
                note_src = "无"

        note_text = " | ".join(
            t.text.replace("\n", " ") for t in sorted(matched_items, key=lambda t: (-t.y, t.x))
        )
        short_s = fmt_num(ps.min_side)
        long_s = fmt_num(ps.max_side)
        has_formula = "是" if FORMULA_RE.search(note_text) else "否"
        proc_tags = extract_process_tags(note_text)

        gkey = (fr_date, fr_handle, fr_title, short_s, long_s, note_text, note_src, proc_tags, has_formula)
        if gkey not in grouped_parts:
            grouped_parts[gkey] = {
                "布局": drawing.layout,
                "下单日期": fr_date,
                "所属图框Handle": fr_handle,
                "轮廓位置": "图框内" if fr else "框外待核",
                "所属图号/标题": fr_title,
                "短边(mm)": short_s,
                "长边(mm)": long_s,
                "数量": 0,
                "备注/文字": note_text,
                "备注来源": note_src,
                "工艺标签": proc_tags,
                "是否含拆单公式": has_formula,
                "handles": [],
                "示例中心X": fmt_num(cx),
                "示例中心Y": fmt_num(cy),
            }
        grouped_parts[gkey]["数量"] += 1
        if len(grouped_parts[gkey]["handles"]) < 5 and ps.handle:
            grouped_parts[gkey]["handles"].append(ps.handle)

    table3_rows = []
    for key in sorted(grouped_parts.keys(), key=lambda k: (k[0], k[1], float(k[3]), float(k[4]), k[5])):
        rec = dict(grouped_parts[key])
        rec["示例Handle(最多5个)"] = ",".join(rec.pop("handles"))
        table3_rows.append(rec)

    return table3_rows


def build_tables(drawings: list[Drawing]) -> ExportTables:
    tables = ExportTables()
    frame_count = 0
    for drawing in drawings:
        frames = [FrameInfo(f"F{frame_count + i:03d}", sh) for i, sh in enumerate(drawing.frames, 1)]
        frame_count += len(frames)
        extract_frame_header_metadata(frames, drawing.texts)
        extra = extract_tables(drawing)
        tables.native_tables.extend(drawing.native_tables)
        tables.index.extend(extra.index)
        tables.materials.extend(extra.materials)
        tables.references.extend(extra.references)
        blocks, warnings = extract_blocks_summary(drawing.blocks, frames)
        tables.blocks.extend(dict(row, 布局=drawing.layout) for row in blocks)
        tables.issues.extend(dict(row, 布局=drawing.layout) for row in warnings)
        for warning in sorted(drawing.warnings):
            add_issue(tables.issues, "中-扫描不完整", "部分对象未读取", warning, layout=drawing.layout)
        collect_cuts(drawing, frames, tables, extra)
        tables.parts.extend(collect_parts(drawing, frames))
        print(
            f"  [{drawing.layout}] 图框 {len(frames)}，有日期 {sum(bool(f.order_date) for f in frames)}，"
            f"加工轮廓 {len(drawing.parts)}，图纸目录 {len(extra.index)}，材料 {len(extra.materials)}"
        )

    select_latest(tables)
    if not tables.latest:
        if not (tables.materials or tables.index or tables.parts or tables.native_tables):
            tables.texts = [text_record(d, t) for d in drawings for t in d.texts]
        add_issue(
            tables.issues,
            "提示-未发现拆单",
            "没有可报价的拆单行",
            "请检查图框和标注格式。仅导出可识别的图纸信息，未推算板件或报价。",
        )
    for rows in (tables.latest, tables.full):
        rows.sort(
            key=lambda r: (
                r["客户姓名"],
                not r["部件编号"],
                code_key(r["部件编号"]),
                r["下单日期"],
                r["图框ID"],
            )
        )
    rank = {"高": 0, "中": 1, "低": 2, "提": 3}
    tables.issues.sort(key=lambda a: (rank.get(a["级别"][0], 9), a["问题类型"], a["对象/编号"]))
    return tables


CUT_COLUMNS = [
    "下单日期",
    "版本状态",
    "客户姓名",
    "产品名称/总要求",
    "图框ID",
    "图框Handle",
    "图框宽",
    "图框高",
    "所属图号/标题",
    "是否汇总框",
    "图框中心X",
    "图框中心Y",
    "类别",
    "部件编号",
    "部件名称",
    "长(mm)",
    "宽(mm)",
    "厚(mm)",
    "数量",
    "数量来源",
    "备注/工艺",
    "原始行",
    "疑似待复核/提示",
    "布局",
    "文字图层",
    "文字Handle",
    "识别来源",
]
PART_COLUMNS = [
    "下单日期",
    "所属图框Handle",
    "所属图号/标题",
    "短边(mm)",
    "长边(mm)",
    "数量",
    "备注/文字",
    "备注来源",
    "工艺标签",
    "是否含拆单公式",
    "示例Handle(最多5个)",
    "示例中心X",
    "示例中心Y",
    "布局",
    "轮廓位置",
]
BLOCK_COLUMNS = ["类别", "图块名", "出现图层", "编码/索引", "名称/值", "比例/附加信息", "数量", "布局"]
ISSUE_COLUMNS = [
    "级别",
    "问题类型",
    "来源表",
    "对象/编号",
    "详细说明",
    "关联图框Handle",
    "中心X",
    "中心Y",
    "原始内容",
    "布局",
]

# 前五张 CSV 的文件名和原有列序保持不变，新字段追加在右侧。
REPORTS = [
    ("latest", "最新定稿下料表", CUT_COLUMNS),
    ("full", "全量下料明细_含历史", CUT_COLUMNS),
    ("parts", "部件加工明细", PART_COLUMNS),
    ("blocks", "材料与索引汇总", BLOCK_COLUMNS),
    ("issues", "疑点与防错体检", ISSUE_COLUMNS),
    ("index", "图纸目录", INDEX_COLUMNS),
    ("materials", "材料表", MATERIAL_COLUMNS),
    ("references", "设备尺寸参考", REFERENCE_COLUMNS),
    ("texts", "图纸文字", TEXT_COLUMNS),
    (
        "pairs",
        "二项尺寸核对",
        [
            "类别",
            "尺寸一(mm)",
            "尺寸二(mm)",
            "标注数量",
            "处理建议",
            "原始标注",
            "图框ID",
            "布局",
            "图层",
            "文字Handle",
            "X",
            "Y",
        ],
    ),
]


def numbered_reports():
    """10 已分配给原生表，扩展清单从 11 起编号。"""
    reports = [*REPORTS, *(report.csv() for report in EXTRA_REPORTS)]
    for number, (key, title, columns) in enumerate(reports, 1):
        yield number if number < 10 else number + 1, key, title, columns


def csv_value(val):
    if isinstance(val, str) and val.lstrip().startswith(("=", "+", "-", "@")):
        if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", val):
            return "'" + val
    return val


def write_csv(path: Path, headers: list[str], rows: Iterable[dict]) -> int:
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: csv_value(row.get(k, "")) for k in headers})
            count += 1
    return count


def analyze_dxf(
    dxf_path: Path,
    *,
    frame_layers=FRAME_LAYERS,
    part_layers=PROCESS_LAYERS,
    layouts=(),
    drawing_unit="mm",
    progress=None,
) -> ExportTables:
    print(f"\n正在读取 {dxf_path.name}", flush=True)
    if progress:
        progress("读取 DXF 文件")
    doc, mode = read_dxf_safely(dxf_path)
    print(f"  DXF {doc.dxfversion}，读取模式 {mode}")
    wanted = {n.casefold() for n in layouts or ()}
    selected = [s for s in doc.layouts if not wanted or s.name.casefold() in wanted]
    if wanted - {s.name.casefold() for s in selected}:
        raise ValueError("布局不存在。可选布局为 " + "、".join(doc.layout_names()))
    selected.sort(key=lambda s: s.name.casefold() != "model")
    drawings = []
    for index, layout in enumerate(selected, 1):
        if progress:
            progress(f"扫描布局 {index}/{len(selected)} · {layout.name}")
        drawings.append(scan_layout(layout, frame_layers, part_layers, drawing_unit))
    if progress:
        progress("整理板件、材料与版本")
    tables = build_tables(drawings)
    from drawing.cabinet.dxf import Reader
    from drawing.cabinet.report import attach

    if progress:
        progress("核对三维板件与接触关系")
    attach(tables, Reader(drawing_unit).read(selected))
    if mode == "recover":
        add_issue(
            tables.issues,
            "中-源图修复",
            "图纸以恢复模式读入",
            "源文件存在结构异常。请对照原图检查是否缺失图框、文字或表格。",
        )
    return tables


def write_reports_csv(dxf_path: Path, tables: ExportTables, base: Path, *, skip_empty=False):
    base.mkdir(parents=True, exist_ok=True)
    for i, key, title, columns in numbered_reports():
        rows = getattr(tables, key)
        if rows or (not skip_empty and i <= 5):
            count = write_csv(base / f"{dxf_path.stem}_{i}_{title}.csv", columns, rows)
            print(f"  [{i}] {title} {count} 行")
    for i, table in enumerate(tables.native_tables, 1):
        path = base / f"{dxf_path.stem}_10_原生表_{i:02d}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([csv_value(value) for value in row] for row in table.rows)
        print(f"  [10] 原生表 {i:02d}  {len(table.rows)} 行")


def process_dxf(
    dxf_path: Path,
    output_dir: Path | None = None,
    *,
    frame_layers=FRAME_LAYERS,
    part_layers=PROCESS_LAYERS,
    layouts=(),
    skip_empty=False,
    drawing_unit="mm",
) -> ExportTables:
    tables = analyze_dxf(
        dxf_path, frame_layers=frame_layers, part_layers=part_layers, layouts=layouts, drawing_unit=drawing_unit
    )
    write_reports_csv(dxf_path, tables, output_dir or dxf_path.parent, skip_empty=skip_empty)
    return tables


def main(argv=None) -> int:
    from export_cli import run

    return run("csv", argv)


if __name__ == "__main__":
    sys.exit(main())
