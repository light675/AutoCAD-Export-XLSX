"""
全屋定制 CAD（DXF）工厂拆单一键导出 CSV 脚本 v2
针对包含 PH-图框内框 + 顶部标题栏（下单日期/产品名称/客户姓名）+ PH-部件拆单 + dop_* 标注块的图纸设计

相比 v1 的核心升级：
  1. 自动读取每个图框上方标题栏的「下单日期」「产品名称/总要求」「客户姓名」，解决新旧改版混算痛点
  2. 新增「1_最新定稿下料表.csv」：按部件编号自动保留最新下单日期（剔除汇总参考框重复），保留全量表供溯源
  3. 修复「所属图号/标题」全空问题：同时扫描框内 EL/DD/DT 文字及动态块属性锚点
  4. 修复误解析与脏字：跳过「沉口/凹槽」说明、识别中文量词（一块/两块等）、清理名称中残留的「拆单」
  5. 收紧表 3（PH-部件拆单）框外近邻文字匹配（≤80mm 且排除长段多行拆单文本），避免串字
  6. 合并表 4（dop_材料标注）跨图层数量，并保留「出现图层」列
  7. 升级表 5（疑点与防错体检）：区分「高-同日多框冲突」与「提示-已被新版日期替代」

输出 5 个 UTF-8-SIG CSV（Windows Excel 双击可直接打开不乱码）：
  1. <图纸名>_1_最新定稿下料表.csv
  2. <图纸名>_2_全量下料明细_含历史.csv
  3. <图纸名>_3_部件加工明细.csv
  4. <图纸名>_4_材料与索引汇总.csv
  5. <图纸名>_5_疑点与防错体检.csv

安装依赖：pip install ezdxf
运行方式：
  python export_factory_csv.py 示例图纸.dxf
  python export_factory_csv.py                           # 处理同级目录所有 .dxf
"""

from __future__ import annotations

import csv
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import ezdxf
from ezdxf import recover

# ================= 可按实际图纸习惯调整的配置 =================
FRAME_LAYER = "PH-图框内框"        # 拆单说明/图框所在图层
PROCESS_LAYER = "PH-部件拆单"      # 部件加工矩形框所在图层（跳过 0 层和 5 层干扰）

MIN_FRAME_SIDE = 100.0             # 图框最小边长过滤（mm）
MIN_PART_SIDE = 10.0               # PH-部件拆单 最小长边过滤（mm）
ROUND_DIGITS = 1                   # 尺寸保留小数位

# 标题栏（下单日期、产品名称、客户姓名）相对 PH-图框内框顶边 max_y 的搜索比例
HEADER_ABOVE_RATIO = 0.28          # 向上搜索最大比例（相对图框高度）
HEADER_INSIDE_TOP_RATIO = 0.12     # 兼容标题栏略微落在内框顶边内的情况
HEADER_X_MARGIN_RATIO = 0.04       # 水平方向容差比例

# PH-部件拆单 框外近邻文字兜底规则（收紧以防把大段拆单说明错挂到单个矩形框）
NEARBY_TEXT_MAX = 80.0
NEARBY_MAX_TEXT_LEN = 32
NEARBY_MAX_NEWLINES = 1

# 汇总参考框判定阈值（如全屋地脚线/天花线总表，存在专框详图时避免覆盖）
SUMMARY_FRAME_MIN_ROWS = 15
SUMMARY_FRAME_MIN_CODES = 10

IGNORE_XREF_BLOCKS = True          # 是否忽略带 $0$/$1$/$3$ 或 DorLib/WINLIB 的底图块
INCLUDE_PAGE_NUM_BLOCK = False     # 是否输出 PH-页码编号（通常全为模板占位文字）

# 常见需提醒“待确认/改版/待复尺”的关键词
PENDING_KEYWORDS = ("作废", "待定", "待确定", "待确认", "预长", "复尺", "试用", "？", "?")

# 常见错别字映射提醒
TYPO_MAP = {
    "玄光": "疑似错字：玄光（疑为玄关）",
    "开光": "疑似错字：开光（疑为开关）",
    "筹板": "疑似错字：筹板（疑为层板/抽板）",
}

# 加工工艺标签识别关键词
PROCESS_TAGS = (
    "背板槽", "灯带", "开槽", "倒圆角", "倒5mm圆角", "活板孔",
    "托底轨", "导轨板", "带锁", "感应开关", "翘板开关", "翘板开光",
    "走线槽", "一面好", "双面好", "三面好", "四面好", "备用层板", "固定层板",
)
# =============================================================

# 部件/柜体编号正则（如 B1101-1号、T1401-2号、HB1302-1号、G1201号、Z1202号、G0101-1）
PART_CODE_RE = re.compile(
    r"(?<![A-Za-z0-9])((?:HB|HX|B|D|T|X|G|Z|L)\d{2,4}(?:-\d+)?号?)(?![A-Za-z0-9])"
)
# 图号正则（EL-12-02、DD-01-01、DT-01-02）
SHEET_CODE_RE = re.compile(r"(?<![A-Za-z0-9])((?:EL|DD|DT)-\d{2}(?:-\d{2})?)(?![A-Za-z0-9])", re.IGNORECASE)
# 排除图号/灯带型号/材料代号误识别为部件编号
NON_PART_CODE_RE = re.compile(
    r"^(?:EL|DD|DT|DR|LP|PH|CT|GL|MT|PT|ST|UP|WD)-?\d", re.IGNORECASE
)
# 日期正则（支持 20261127 / 2026-11-27 / 2026.11.27 / 2026/11/27）
DATE_RE = re.compile(r"(?<!\d)(20\d{2})[-./年]?([01]\d)[-./月]?([0-3]\d)(?:日)?(?!\d)")

# 中文数字量词支持（用于「备料380*280*56一块」等）
CN_NUM_MAP = {
    "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
}

# 匹配带可选“长/宽/高/厚/深”前缀或后缀的三维算料公式 + 可选 “=数字” 或 中文量词
_NUM_PRE = r"(?:长|宽|高|厚|深)?"
_NUM_POST = r"(?:长|宽|高|厚|深|mm|MM)?"
FORMULA_RE = re.compile(
    rf"{_NUM_PRE}\s*(\d+(?:\.\d+)?)\s*{_NUM_POST}"
    rf"\s*[*×xX]\s*"
    rf"{_NUM_PRE}\s*(\d+(?:\.\d+)?)\s*{_NUM_POST}"
    rf"\s*[*×xX]\s*"
    rf"{_NUM_PRE}\s*(\d+(?:\.\d+)?)\s*{_NUM_POST}"
    rf"(?:\s*=\s*(\d+(?:\.\d+)?)|\s*([一二两三四五六七八九十]|\d+)\s*(?:块|条|个|片|张|根|扇|组|套))?"
)

# 含三维乘号但属于“开槽/沉口/缺口”工艺说明（无 =数量 时跳过，不当作下料板件）
NON_CUT_FEATURE_RE = re.compile(r"(?:沉口|深槽|凹槽|工艺缝|工艺口|胶缝|缺口|空位|龙骨)")
OPEN_DEEP_RE = re.compile(r"开\s*[^=\n]{0,30}深")

# 常规非下料说明（含乘号但不报漏解析）
IGNORE_STAR_RE = re.compile(
    r"(?:工艺缝|胶缝|空位|龙骨|开槽|沉口|\d+\s*宽\s*[*×xX]\s*\d+\s*深|出线|见面\s*\d+|钉\s*\d+\s*[*×xX]\s*\d+)"
)
# 含乘号的数字表达式（2个数及以上），用于捕获疑似漏解析行
ANY_MULT_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:长|宽|高|厚|深|mm)?\s*[*×xX]\s*(?:长|宽|高|厚|深)?\s*\d+(?:\.\d+)?"
)

# 标题栏固定表头词（排除出业务正文；如图纸标题栏含品牌英文词，可自行追加）
HEADER_STATIC_WORDS = {
    "产品名称", "规格尺寸", "下单日期", "客户姓名", "页码",
}

# 图框内无意义的方位/视图短词（避免覆盖真实部件名）
TRIVIAL_LABELS = {
    "面", "底", "上", "下", "左", "右", "前", "后", "侧", "中",
    "上面", "下面", "下底", "左侧", "右侧", "中竖", "中横",
    "侧视图", "正视图", "俯视图", "平面图", "立面图", "剖面图",
    "长", "宽", "厚", "高", "深", "待定", "余同", "拆单", "备料",
}
SHORT_SUBNAMES = (
    "弧板", "弧线", "内弧枋", "外弧枋", "弧枋", "上弧枋", "下弧枋",
    "平板", "直板", "面板", "层板", "底板", "顶板", "侧板", "背板",
    "下条", "后挡", "竖板", "横板", "封板", "上线", "下线",
)


@dataclass
class TextItem:
    x: float
    y: float
    height: float
    text: str
    is_mtext: bool
    handle: str


@dataclass
class PolyShape:
    layer: str
    pts: list[tuple[float, float]]
    bbox: tuple[float, float, float, float]  # min_x, min_y, max_x, max_y
    width: float       # 外接水平宽
    height: float      # 外接垂直高
    min_side: float    # 真实短边（4顶点四边形按边长计算）
    max_side: float    # 真实长边
    area: float
    handle: str

    @property
    def center(self) -> tuple[float, float]:
        return ((self.bbox[0] + self.bbox[2]) / 2.0, (self.bbox[1] + self.bbox[3]) / 2.0)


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


def read_dxf_safely(path: Path):
    """兼容 UTF-8、GBK（AutoCAD 2004/2006）以及不规范 DXF 文件头的读取。"""
    try:
        return ezdxf.readfile(str(path)), "utf-8/auto"
    except Exception as err1:
        try:
            return ezdxf.readfile(str(path), encoding="gbk"), "gbk"
        except Exception:
            try:
                doc, _auditor = recover.readfile(str(path))
                return doc, "recover"
            except Exception as err3:
                raise RuntimeError(f"无法读取 DXF ({path.name}): {err1} | {err3}") from err3


def clean_cad_text(raw: str) -> str:
    """清理常见 CAD 控制符（%%d/%%c/%%p 等）并统一换行。"""
    s = raw.replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\\P", "\n").replace("\\p", "\n")
    s = re.sub(r"%%[dD]", "°", s)
    s = re.sub(r"%%[cC]", "Φ", s)
    s = re.sub(r"%%[pP]", "±", s)
    s = re.sub(r"%%[uUoO]", "", s)
    return s.strip()


def extract_mtext_plain(entity) -> str:
    try:
        raw = entity.plain_text()
    except Exception:
        raw = getattr(entity, "text", "")
    return clean_cad_text(raw)


def get_text_anchor(entity) -> tuple[float, float]:
    try:
        _align, p1, p2 = entity.get_placement()
        pt = p2 if p2 is not None else p1
        return (float(pt.x), float(pt.y))
    except Exception:
        pt = entity.dxf.insert
        return (float(pt.x), float(pt.y))


def collect_texts(msp) -> list[TextItem]:
    items: list[TextItem] = []
    for e in msp.query("TEXT"):
        content = clean_cad_text(getattr(e.dxf, "text", ""))
        if not content:
            continue
        x, y = get_text_anchor(e)
        h = float(getattr(e.dxf, "height", 50.0) or 50.0)
        items.append(
            TextItem(
                x=x, y=y, height=h, text=content, is_mtext=False,
                handle=getattr(e.dxf, "handle", ""),
            )
        )

    for e in msp.query("MTEXT"):
        content = extract_mtext_plain(e)
        if not content:
            continue
        pt = e.dxf.insert
        h = float(getattr(e.dxf, "char_height", 50.0) or 50.0)
        items.append(
            TextItem(
                x=float(pt.x), y=float(pt.y), height=h, text=content, is_mtext=True,
                handle=getattr(e.dxf, "handle", ""),
            )
        )
    return items


def dedupe_ring_points(pts: list[tuple[float, float]], tol: float = 1e-3) -> list[tuple[float, float]]:
    if not pts:
        return []
    cleaned = [pts[0]]
    for p in pts[1:]:
        if math.hypot(p[0] - cleaned[-1][0], p[1] - cleaned[-1][1]) > tol:
            cleaned.append(p)
    if len(cleaned) >= 2 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) <= tol:
        cleaned.pop()
    return cleaned


def make_poly_shape(layer: str, raw_pts: list[tuple[float, float]], is_closed: bool, handle: str) -> PolyShape | None:
    if len(raw_pts) < 3:
        return None
    closed = is_closed or (
        math.hypot(raw_pts[0][0] - raw_pts[-1][0], raw_pts[0][1] - raw_pts[-1][1]) <= 1e-2
    )
    if not closed:
        return None
    pts = dedupe_ring_points(raw_pts)
    if len(pts) < 3:
        return None

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    bb_w = max_x - min_x
    bb_h = max_y - min_y

    if len(pts) == 4:
        e1 = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        e2 = math.hypot(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
        min_side, max_side = sorted((e1, e2))
    else:
        min_side, max_side = sorted((bb_w, bb_h))

    area = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    area = abs(area) / 2.0

    return PolyShape(
        layer=layer,
        pts=pts,
        bbox=(min_x, min_y, max_x, max_y),
        width=bb_w,
        height=bb_h,
        min_side=min_side,
        max_side=max_side,
        area=area,
        handle=handle,
    )


def collect_closed_shapes(msp, target_layers: set[str]) -> list[PolyShape]:
    target_lower = {ln.lower() for ln in target_layers}
    shapes: list[PolyShape] = []

    for e in msp.query("LWPOLYLINE"):
        layer = getattr(e.dxf, "layer", "")
        if layer.lower() not in target_lower:
            continue
        pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
        is_closed = bool(getattr(e, "is_closed", False) or getattr(e, "closed", False))
        sh = make_poly_shape(layer, pts, is_closed, getattr(e.dxf, "handle", ""))
        if sh:
            shapes.append(sh)

    for e in msp.query("POLYLINE"):
        if getattr(e, "is_3d_polyline", False):
            continue
        layer = getattr(e.dxf, "layer", "")
        if layer.lower() not in target_lower:
            continue
        pts = [(float(p[0]), float(p[1])) for p in e.points()]
        is_closed = bool(getattr(e, "is_closed", False) or getattr(e, "closed", False))
        sh = make_poly_shape(layer, pts, is_closed, getattr(e.dxf, "handle", ""))
        if sh:
            shapes.append(sh)

    return shapes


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
    return point_in_poly(x, y, shape.pts)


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


def find_enclosing_frame(x: float, y: float, frames_asc: list[FrameInfo], margin_ratio: float = 0.0) -> FrameInfo | None:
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


def parse_valid_date(text: str) -> str:
    """提取合法 YYYYMMDD 日期（月份 01-12，日期 01-31）。"""
    for m in DATE_RE.finditer(text):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 2020 <= y <= 2035 and 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}{mo:02d}{d:02d}"
    return ""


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
        w, h = fr.shape.width, fr.shape.height
        x_lo = min_x - w * HEADER_X_MARGIN_RATIO
        x_hi = max_x + w * HEADER_X_MARGIN_RATIO
        y_lo = max_y - h * HEADER_INSIDE_TOP_RATIO
        y_hi = max_y + h * HEADER_ABOVE_RATIO

        band: list[TextItem] = []
        for ti in all_texts:
            if not (x_lo <= ti.x <= x_hi and y_lo <= ti.y <= y_hi):
                continue
            # 若该文字严格落在其他更上方的图框内部，则跳过，避免误吸隔壁图框底边文字
            owner = find_enclosing_frame(ti.x, ti.y, frames_asc)
            if owner is not None and owner is not fr:
                continue
            band.append(ti)
        if not band:
            continue

        # 1) 下单日期：优先找「下单日期」标签右侧最近的合法日期，其次取标题带内距顶边最近的合法日期
        date_labels = [ti for ti in band if "下单日期" in ti.text]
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

        # 2) 产品名称 / 总要求
        prod_labels = [ti for ti in band if ti.text.strip() == "产品名称" or ti.text.startswith("产品名称")]
        if prod_labels:
            prod_labels.sort(key=lambda t: abs(t.y - max_y))
            pl = prod_labels[0]
            fr.product_note = find_right_neighbor_text(
                pl, band, max_dx=w * 0.45, max_dy=max(h * 0.06, pl.height * 2.0), exclude_set={"客户姓名", "页码"}
            ).replace("\n", " ")

        # 3) 客户姓名
        cli_labels = [ti for ti in band if ti.text.strip() == "客户姓名" or ti.text.startswith("客户姓名")]
        if cli_labels:
            cli_labels.sort(key=lambda t: abs(t.y - max_y))
            cl = cli_labels[0]
            fr.client_name = find_right_neighbor_text(
                cl, band, max_dx=w * 0.25, max_dy=max(h * 0.06, cl.height * 2.0), exclude_set={"页码"}
            ).replace("\n", " ")


def extract_part_code(text: str) -> str:
    for m in PART_CODE_RE.finditer(text):
        code = m.group(1)
        if NON_PART_CODE_RE.match(code):
            continue
        return code
    return ""


def clean_part_name(name: str) -> str:
    """清理部件名称中残留的孤立「拆单」/「备料」标记与多余分隔符。"""
    s = re.sub(r"拆单", "", name)
    s = re.sub(r"\s+", " ", s).strip(" ，,、:：;；/|-")
    return s


def fmt_num(val: float) -> str:
    r = round(val, ROUND_DIGITS)
    if float(r).is_integer():
        return str(int(r))
    return f"{r:.{ROUND_DIGITS}f}".rstrip("0").rstrip(".")


def cluster_single_line_texts(texts: list[TextItem]) -> list[str]:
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

    return ["\n".join(t.text for t in st) for st in stacks]


def parse_flags(text: str) -> tuple[list[str], list[str]]:
    pending = [kw for kw in PENDING_KEYWORDS if kw in text]
    typos = [msg for wrong, msg in TYPO_MAP.items() if wrong in text]
    return pending, typos


def parse_qty(num_str: str | None, cn_str: str | None) -> tuple[int | float, str]:
    if num_str is not None:
        q = float(num_str)
        return (int(q) if q.is_integer() else q), "公式"
    if cn_str is not None:
        if cn_str.isdigit():
            return int(cn_str), "中文量词"
        return CN_NUM_MAP.get(cn_str, 1), "中文量词"
    return 1, "未写默认1"


def parse_block_cutlist(raw_text: str, fallback_code: str = "") -> tuple[list[dict], list[str]]:
    """从一段保留换行顺序的文本块中解析拆单公式及疑似漏解析行。"""
    cur_code = ""
    cur_parent_name = ""
    cur_name = ""
    parsed: list[dict] = []
    missed_stars: list[str] = []

    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    i = 0
    while i < len(lines):
        line = lines[i]
        m = FORMULA_RE.search(line)
        if m:
            before = line[:m.start()].strip(" ，,、:：;；()（）")
            after = line[m.end():].strip(" ，,、:：;；")
            has_explicit_qty = (m.group(4) is not None) or (m.group(5) is not None)

            # 跳过「板底开250*55*5深的沉口」「开5*5*...槽」等非下料工艺特征
            if not has_explicit_qty and (
                NON_CUT_FEATURE_RE.search(line) or OPEN_DEEP_RE.search(line)
            ):
                i += 1
                continue

            if before and re.search(r"(?:工艺缝|空位|龙骨|开槽)$", before) and not has_explicit_qty:
                i += 1
                continue

            code_in_before = extract_part_code(before)
            if code_in_before:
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
                        for k in ("好", "（", "(", "现场", "拼", "包", "槽", "漆", "纹", "隼", "榫", "倒", "开", "切")
                    )
                ):
                    break
                if nxt.strip() in TRIVIAL_LABELS:
                    j += 1
                    continue
                extra_notes.append(nxt)
                tail_notes.append(nxt)
                j += 1

            L = float(m.group(1))
            W = float(m.group(2))
            T = float(m.group(3))
            qty_out, qty_src = parse_qty(m.group(4), m.group(5))

            min_dim, max_dim = min(L, W, T), max(L, W, T)
            item_type = "疑似整柜外廓" if (min_dim >= 300.0 and max_dim >= 1000.0) else "板件/线条"

            note_str = " ".join(extra_notes)
            tail_str = " ".join(tail_notes)
            combined_ctx = f"{cur_name} {note_str} {line}"
            pending, typos = parse_flags(combined_ctx)
            flag_str = "；".join(pending + typos)

            parsed.append({
                "code": cur_code or fallback_code,
                "name": clean_part_name(cur_name) or cur_name,
                "L": fmt_num(L),
                "W": fmt_num(W),
                "T": fmt_num(T),
                "qty": qty_out,
                "qty_src": qty_src,
                "item_type": item_type,
                "note": note_str,
                "tail_note": tail_str,
                "raw": line,
                "flags": flag_str,
                "pending": pending,
                "typos": typos,
            })
            i = j
            continue

        if ANY_MULT_RE.search(line) and not IGNORE_STAR_RE.search(line):
            missed_stars.append(line)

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


def is_xref_name(name: str) -> bool:
    return bool(re.search(r"\$\d+\$|DorLib|WINLIB", name, re.IGNORECASE))


def extract_blocks_summary(msp, frames_asc: list[FrameInfo]) -> tuple[list[dict], list[dict]]:
    """
    解析 INSERT 块属性：
      - 材料标注跨图层自动合并数量，并保留「出现图层」列
      - 同时用块插入点及属性文本坐标（含 5% 边距容差）把图号/大样标题挂回所属图框
    """
    mat_counts = Counter()
    mat_layers: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    mat_code_to_names: dict[str, set[str]] = defaultdict(set)
    mat_name_to_codes: dict[str, set[str]] = defaultdict(set)
    other_counter = Counter()

    for ins in msp.query("INSERT"):
        bname = getattr(ins.dxf, "name", "")
        layer = getattr(ins.dxf, "layer", "")
        if IGNORE_XREF_BLOCKS and (is_xref_name(bname) or is_xref_name(layer)):
            continue
        if not INCLUDE_PAGE_NUM_BLOCK and (layer == "PH-页码编号" or bname == "A$C1D996BF6"):
            continue

        pos = ins.dxf.insert
        px, py = float(pos.x), float(pos.y)
        attrs: dict[str, str] = {}
        attr_pts: list[tuple[float, float]] = [(px, py)]
        for att in getattr(ins, "attribs", ()):
            tag = getattr(att.dxf, "tag", "").strip()
            val = clean_cad_text(getattr(att.dxf, "text", ""))
            if tag and val:
                attrs[tag] = val
                try:
                    ap = att.dxf.insert
                    attr_pts.append((float(ap.x), float(ap.y)))
                except Exception:
                    pass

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
            title_val = attrs.get("立面图", "")
            scale_val = attrs.get("Scale:1:30", "") or next((v for v in vals if "Scale:" in v), "")
            idx_a = attrs.get("A", "")
            num2 = attrs.get("NUM2", "") or attrs.get("XX-XX-XX", "")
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
        rows.append({
            "类别": cat,
            "图块名": bname,
            "出现图层": "、".join(sorted(mat_layers[(cat, bname, code, mname)])),
            "编码/索引": code,
            "名称/值": mname,
            "比例/附加信息": "",
            "数量": qty,
        })
    for (cat, bname, layer, code, name_val, extra), qty in sorted(other_counter.items()):
        rows.append({
            "类别": cat,
            "图块名": bname,
            "出现图层": layer,
            "编码/索引": code,
            "名称/值": name_val,
            "比例/附加信息": extra,
            "数量": qty,
        })

    mat_anomalies = []
    for code, names in sorted(mat_code_to_names.items()):
        if len(names) > 1:
            mat_anomalies.append({
                "级别": "高-材料编码撞车",
                "问题类型": "同码不同名",
                "来源表": "4_材料与索引汇总",
                "对象/编号": code,
                "详细说明": f"编码 {code} 同时对应多个名称：{sorted(names)}",
                "关联图框Handle": "",
                "中心X": "",
                "中心Y": "",
                "原始内容": " / ".join(sorted(names)),
            })
    for mname, codes in sorted(mat_name_to_codes.items()):
        if len(codes) > 1:
            mat_anomalies.append({
                "级别": "中-材料命名不统一",
                "问题类型": "同名不同码",
                "来源表": "4_材料与索引汇总",
                "对象/编号": mname,
                "详细说明": f"材料「{mname}」对应了多个编码：{sorted(codes)}",
                "关联图框Handle": "",
                "中心X": "",
                "中心Y": "",
                "原始内容": " / ".join(sorted(codes)),
            })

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


def write_csv(path: Path, headers: list[str], rows: Iterable[dict]) -> int:
    count = 0
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
            count += 1
    return count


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


def process_dxf(dxf_path: Path) -> None:
    print(f"\n正在读取: {dxf_path.name}")
    doc, mode = read_dxf_safely(dxf_path)
    print(f"  DXF 版本: {getattr(doc, 'dxfversion', '未知')} | 读取模式: {mode}")
    msp = doc.modelspace()

    # 1. 读取所有文字与目标图层闭合轮廓
    all_texts = collect_texts(msp)
    target_shapes = collect_closed_shapes(msp, {FRAME_LAYER, PROCESS_LAYER})

    frame_shapes = [
        s for s in target_shapes
        if s.layer.lower() == FRAME_LAYER.lower() and s.max_side >= MIN_FRAME_SIDE
    ]
    part_shapes = [
        s for s in target_shapes
        if s.layer.lower() == PROCESS_LAYER.lower() and s.max_side >= MIN_PART_SIDE
    ]

    if not frame_shapes and not part_shapes:
        print(f"  [提示] 未发现「{FRAME_LAYER}」或「{PROCESS_LAYER}」图层上的闭合框，请检查顶部配置。")

    frame_shapes.sort(key=lambda s: s.area)
    frames_asc = [
        FrameInfo(frame_id=f"F{idx:03d}", shape=sh)
        for idx, sh in enumerate(frame_shapes, start=1)
    ]

    # 2. 提取顶部标题栏（下单日期 / 产品名称 / 客户姓名）
    extract_frame_header_metadata(frames_asc, all_texts)

    # 3. 提取图块材料/索引（同时挂回 *U* 图号/标题）
    table4_rows, anomalies = extract_blocks_summary(msp, frames_asc)

    # 4. 将框内文字分配给最小外包图框，并补充抓取框内 EL/DD/DT 图号
    for ti in all_texts:
        fr = find_enclosing_frame(ti.x, ti.y, frames_asc)
        if fr:
            fr.texts.append(ti)
    attach_titles_from_frame_texts(frames_asc)

    # 5. 解析每个图框的拆单下料公式
    full_rows: list[dict] = []
    frame_items_map: dict[str, list[dict]] = defaultdict(list)
    shorthand_sun_count = 0
    seen_typos: set[tuple[str, str, str]] = set()
    missing_date_frames: list[FrameInfo] = []

    for fr in frames_asc:
        title_str = " | ".join(fr.titles)
        cx, cy = fr.shape.center
        mtexts = [t for t in fr.texts if t.is_mtext]
        stexts = [t for t in fr.texts if not t.is_mtext]

        blocks: list[str] = [mt.text for mt in sorted(mtexts, key=lambda t: (-t.y, t.x))]
        blocks.extend(cluster_single_line_texts(stexts))

        all_codes_in_frame = set()
        for blk in blocks:
            for m in PART_CODE_RE.finditer(blk):
                c = m.group(1)
                if not NON_PART_CODE_RE.match(c):
                    all_codes_in_frame.add(c)
        fallback_code = next(iter(all_codes_in_frame)) if len(all_codes_in_frame) == 1 else ""

        parsed_for_frame: list[dict] = []
        for blk in blocks:
            if "隼" in blk:
                shorthand_sun_count += blk.count("隼")
            items, missed_stars = parse_block_cutlist(blk, fallback_code=fallback_code)
            parsed_for_frame.extend(items)
            for ms in missed_stars:
                anomalies.append({
                    "级别": "中-疑似漏解析",
                    "问题类型": "含乘号未识别",
                    "来源表": "2_全量下料明细_含历史",
                    "对象/编号": fr.frame_id,
                    "详细说明": "包含乘号数字但未匹配标准长*宽*厚公式，请核查是否为有效板件",
                    "关联图框Handle": fr.shape.handle,
                    "中心X": fmt_num(cx),
                    "中心Y": fmt_num(cy),
                    "原始内容": ms,
                })

        if parsed_for_frame and not fr.order_date:
            missing_date_frames.append(fr)

        # 识别「全屋总表/汇总参考框」（例如大量地脚线/天花线集中写在一张大框里）
        distinct_codes_fr = {it["code"] for it in parsed_for_frame if it["code"]}
        fr.is_summary_frame = (
            len(parsed_for_frame) >= SUMMARY_FRAME_MIN_ROWS
            and len(distinct_codes_fr) >= SUMMARY_FRAME_MIN_CODES
        )

        for it in parsed_for_frame:
            row = {
                "下单日期": fr.order_date,
                "版本状态": "",  # 稍后统一判定
                "客户姓名": fr.client_name,
                "产品名称/总要求": fr.product_note,
                "图框ID": fr.frame_id,
                "图框Handle": fr.shape.handle,
                "图框宽": fmt_num(fr.shape.width),
                "图框高": fmt_num(fr.shape.height),
                "所属图号/标题": title_str,
                "是否汇总框": "是" if fr.is_summary_frame else "否",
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
                "_pending": it["pending"],
                "_typos": it["typos"],
                "_tail_note": it["tail_note"],
                "_fw": fr.shape.width,
                "_fh": fr.shape.height,
            }
            full_rows.append(row)
            frame_items_map[fr.frame_id].append(row)

    # 6. 基于「下单日期 + 汇总框标志」自动确定每个部件编号的最新定稿版本
    code_to_rows: dict[str, list[dict]] = defaultdict(list)
    for r in full_rows:
        if r["部件编号"]:
            code_to_rows[r["部件编号"]].append(r)

    latest_rows: list[dict] = []
    superseded_rows_count = 0

    for code, rows_c in sorted(code_to_rows.items()):
        # 若该编号同时存在专框详图和汇总参考框，则优先使用专框详图
        detail_rows = [r for r in rows_c if r["是否汇总框"] == "否"]
        summary_rows = [r for r in rows_c if r["是否汇总框"] == "是"]
        candidates = detail_rows if detail_rows else summary_rows

        for r in summary_rows:
            if detail_rows:
                r["版本状态"] = "汇总表参考(已由专框替代)"

        # 按下单日期降序比较（无日期排最后）
        max_date = max((r["下单日期"] for r in candidates if r["下单日期"]), default="")
        if max_date:
            newest_group = [r for r in candidates if r["下单日期"] == max_date]
            older_group = [r for r in candidates if r["下单日期"] != max_date]
        else:
            newest_group = candidates
            older_group = []

        # 检查最新日期组内是否仍存在多个不同图框且规格不同
        newest_handles = {r["图框Handle"] for r in newest_group}
        newest_specs_by_handle: dict[str, list[str]] = defaultdict(list)
        for r in newest_group:
            newest_specs_by_handle[r["图框Handle"]].append(f"{r['长(mm)']}*{r['宽(mm)']}*{r['厚(mm)']}={r['数量']}")
        distinct_handle_sigs = {tuple(sorted(v)) for v in newest_specs_by_handle.values()}

        has_same_date_conflict = len(newest_handles) >= 2 and len(distinct_handle_sigs) >= 2
        if has_same_date_conflict:
            for r in newest_group:
                r["版本状态"] = "同日多框冲突(待核)"
            desc = "；".join(
                f"{r['图框ID']}({r['下单日期'] or '无日期'}): {r['长(mm)']}*{r['宽(mm)']}*{r['厚(mm)']}={r['数量']}"
                for r in newest_group[:6]
            )
            anomalies.append({
                "级别": "高-同日多框冲突",
                "问题类型": "同日同编号尺寸不一",
                "来源表": "1_最新定稿下料表",
                "对象/编号": code,
                "详细说明": f"编号 {code} 在同一最新日期({max_date or '无日期'})出现多个内容不同的图框，无法自动判定定稿，请人工核对：{desc}",
                "关联图框Handle": newest_group[0]["图框Handle"],
                "中心X": newest_group[0]["图框中心X"],
                "中心Y": newest_group[0]["图框中心Y"],
                "原始内容": desc,
            })
        elif len(newest_handles) >= 2:
            # 多框内容完全一致：保留第一份进最新表，其余标记为「同日重复拷贝」
            keep_handle = newest_group[0]["图框Handle"]
            for r in newest_group:
                if r["图框Handle"] == keep_handle:
                    r["版本状态"] = "最新定稿(已去重重复框)"
                else:
                    r["版本状态"] = "同日重复框(已去重)"
            anomalies.append({
                "级别": "提示-已自动去重",
                "问题类型": "同日完全重复图框",
                "来源表": "1_最新定稿下料表",
                "对象/编号": code,
                "详细说明": f"编号 {code} 在 {max_date or '无日期'} 存在 {len(newest_handles)} 个规格完全相同的图框，最新表已自动仅留 1 份",
                "关联图框Handle": keep_handle,
                "中心X": newest_group[0]["图框中心X"],
                "中心Y": newest_group[0]["图框中心Y"],
                "原始内容": f"保留 {newest_group[0]['图框ID']}，去除其余 {len(newest_handles) - 1} 框",
            })
        else:
            for r in newest_group:
                r["版本状态"] = "最新定稿" if max_date else "无日期保留(待核)"

        for r in older_group:
            r["版本状态"] = f"历史旧版(已被{max_date}替代)"
            superseded_rows_count += 1

        if older_group and max_date:
            old_dates = sorted({r["下单日期"] or "无日期" for r in older_group})
            old_desc = "；".join(
                f"{r['图框ID']}({r['下单日期'] or '无日期'}): {r['长(mm)']}*{r['宽(mm)']}*{r['厚(mm)']}={r['数量']}"
                for r in older_group[:4]
            )
            new_desc = "；".join(
                f"{r['图框ID']}({max_date}): {r['长(mm)']}*{r['宽(mm)']}*{r['厚(mm)']}={r['数量']}"
                for r in newest_group[:4]
            )
            anomalies.append({
                "级别": "提示-已被新版日期替代",
                "问题类型": "跨日期自动取新",
                "来源表": "2_全量下料明细_含历史",
                "对象/编号": code,
                "详细说明": f"旧版日期 {old_desc} 已自动归档；最新表采用 {new_desc}",
                "关联图框Handle": newest_group[0]["图框Handle"],
                "中心X": newest_group[0]["图框中心X"],
                "中心Y": newest_group[0]["图框中心Y"],
                "原始内容": f"旧日期:{','.join(old_dates)} -> 新日期:{max_date}",
            })

    # 无编号行（如抽屉子板件）：全部保留进最新表并提示按日期核对
    for r in full_rows:
        if not r["部件编号"]:
            r["版本状态"] = "无编号保留(按日期人工核)"

    # 汇总进 1_最新定稿下料表
    for r in full_rows:
        if r["版本状态"] in (
            "最新定稿",
            "最新定稿(已去重重复框)",
            "同日多框冲突(待核)",
            "无日期保留(待核)",
            "无编号保留(按日期人工核)",
        ):
            latest_rows.append(r)

    # 针对「最新定稿表」里的有效条目输出待复尺/错别字/缺省数量/整柜外廓提醒（避免旧版噪音刷屏）
    for r in latest_rows:
        raw_with_tail = f"{r['原始行']} {r['_tail_note']}".strip()
        if r["_pending"]:
            anomalies.append({
                "级别": "中-待确认/复尺",
                "问题类型": "待办或预长提示(最新表)",
                "来源表": "1_最新定稿下料表",
                "对象/编号": r["部件编号"] or r["部件名称"],
                "详细说明": f"[{r['下单日期'] or '无日期'}] 命中关键词：{','.join(r['_pending'])}",
                "关联图框Handle": r["图框Handle"],
                "中心X": r["图框中心X"],
                "中心Y": r["图框中心Y"],
                "原始内容": raw_with_tail,
            })
        if r["_typos"]:
            typo_key = (r["图框Handle"], r["部件编号"] or r["部件名称"], "；".join(r["_typos"]))
            if typo_key not in seen_typos:
                seen_typos.add(typo_key)
                anomalies.append({
                    "级别": "低-错别字提醒",
                    "问题类型": "文字勘误",
                    "来源表": "1_最新定稿下料表",
                    "对象/编号": r["部件编号"] or r["部件名称"],
                    "详细说明": "；".join(r["_typos"]),
                    "关联图框Handle": r["图框Handle"],
                    "中心X": r["图框中心X"],
                    "中心Y": r["图框中心Y"],
                    "原始内容": f"{r['部件名称']} | {raw_with_tail}",
                })
        if r["数量来源"] == "未写默认1":
            anomalies.append({
                "级别": "低-核对数量",
                "问题类型": "公式缺省数量",
                "来源表": "1_最新定稿下料表",
                "对象/编号": r["部件编号"] or r["部件名称"],
                "详细说明": "算料公式未写 '=数量' 或中文量词，已按 1 处理，请人工确认",
                "关联图框Handle": r["图框Handle"],
                "中心X": r["图框中心X"],
                "中心Y": r["图框中心Y"],
                "原始内容": r["原始行"],
            })
        if r["类别"] == "疑似整柜外廓":
            anomalies.append({
                "级别": "中-避免误加",
                "问题类型": "疑似整柜外廓尺寸",
                "来源表": "1_最新定稿下料表",
                "对象/编号": r["部件编号"] or r["部件名称"],
                "详细说明": f"三边均偏大 ({r['长(mm)']}*{r['宽(mm)']}*{r['厚(mm)']})，可能为整柜总体尺寸而非单块下料板",
                "关联图框Handle": r["图框Handle"],
                "中心X": r["图框中心X"],
                "中心Y": r["图框中心Y"],
                "原始内容": r["原始行"],
            })

    if missing_date_frames:
        anomalies.append({
            "级别": "低-缺少下单日期",
            "问题类型": "标题栏日期未识别",
            "来源表": "2_全量下料明细_含历史",
            "对象/编号": f"{len(missing_date_frames)} 个图框",
            "详细说明": "这些含拆单公式的图框未能读取到「下单日期」，请确认标题栏是否偏移或缺失："
            + ",".join(f.frame_id for f in missing_date_frames[:15]),
            "关联图框Handle": missing_date_frames[0].shape.handle,
            "中心X": fmt_num(missing_date_frames[0].shape.center[0]),
            "中心Y": fmt_num(missing_date_frames[0].shape.center[1]),
            "原始内容": "",
        })

    if shorthand_sun_count > 0:
        anomalies.append({
            "级别": "提示-习惯简写",
            "问题类型": "工厂简写汇总",
            "来源表": "2_全量下料明细_含历史",
            "对象/编号": "隼 -> 榫",
            "详细说明": f"图框文字中共出现「隼」{shorthand_sun_count} 次，通常为「榫」的习惯简写，仅作汇总提示",
            "关联图框Handle": "",
            "中心X": "",
            "中心Y": "",
            "原始内容": "",
        })

    # 7. 生成 Table 3：部件加工明细（仅扫描 PH-部件拆单，收紧框外近邻匹配）
    part_inside_map: dict[int, list[TextItem]] = defaultdict(list)
    claimed_text_idx: set[int] = set()
    part_shapes_asc = sorted(part_shapes, key=lambda s: s.area)

    for tidx, ti in enumerate(all_texts):
        for pidx, ps in enumerate(part_shapes_asc):
            if point_in_shape(ti.x, ti.y, ps):
                part_inside_map[pidx].append(ti)
                claimed_text_idx.add(tidx)
                break

    unclaimed_texts = [
        ti for tidx, ti in enumerate(all_texts)
        if tidx not in claimed_text_idx and is_valid_nearby_label(ti)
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
                if d <= NEARBY_TEXT_MAX:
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
                "下单日期": fr_date,
                "所属图框Handle": fr_handle,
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

    # 8. 写出 5 个 UTF-8-SIG CSV 文件
    stem = dxf_path.stem
    out1 = dxf_path.with_name(f"{stem}_1_最新定稿下料表.csv")
    out2 = dxf_path.with_name(f"{stem}_2_全量下料明细_含历史.csv")
    out3 = dxf_path.with_name(f"{stem}_3_部件加工明细.csv")
    out4 = dxf_path.with_name(f"{stem}_4_材料与索引汇总.csv")
    out5 = dxf_path.with_name(f"{stem}_5_疑点与防错体检.csv")

    h_cut = [
        "下单日期", "版本状态", "客户姓名", "产品名称/总要求",
        "图框ID", "图框Handle", "图框宽", "图框高", "所属图号/标题", "是否汇总框",
        "图框中心X", "图框中心Y", "类别", "部件编号", "部件名称",
        "长(mm)", "宽(mm)", "厚(mm)", "数量", "数量来源", "备注/工艺", "原始行", "疑似待复核/提示",
    ]
    h3 = [
        "下单日期", "所属图框Handle", "所属图号/标题", "短边(mm)", "长边(mm)", "数量",
        "备注/文字", "备注来源", "工艺标签", "是否含拆单公式", "示例Handle(最多5个)", "示例中心X", "示例中心Y",
    ]
    h4 = ["类别", "图块名", "出现图层", "编码/索引", "名称/值", "比例/附加信息", "数量"]
    h5 = ["级别", "问题类型", "来源表", "对象/编号", "详细说明", "关联图框Handle", "中心X", "中心Y", "原始内容"]

    # 排序：最新表按 部件编号 / 下单日期 排序
    latest_rows.sort(key=lambda r: (r["部件编号"] == "", r["部件编号"], r["下单日期"], r["图框ID"]))
    full_rows.sort(key=lambda r: (r["部件编号"] == "", r["部件编号"], r["下单日期"], r["图框ID"]))
    level_rank = {"高": 0, "中": 1, "低": 2, "提": 3}
    anomalies.sort(key=lambda a: (level_rank.get(a["级别"][0], 9), a["问题类型"], a["对象/编号"]))

    n1 = write_csv(out1, h_cut, latest_rows)
    n2 = write_csv(out2, h_cut, full_rows)
    n3 = write_csv(out3, h3, table3_rows)
    n4 = write_csv(out4, h4, table4_rows)
    n5 = write_csv(out5, h5, anomalies)

    dated_cnt = sum(1 for fr in frames_asc if fr.order_date)
    titled_cnt = sum(1 for fr in frames_asc if fr.titles)
    print(
        f"  [图框扫描] 共 {len(frames_asc)} 个「{FRAME_LAYER}」图框"
        f"（识别到下单日期 {dated_cnt} 个，图号/标题 {titled_cnt} 个），"
        f"{len(part_shapes)} 个「{PROCESS_LAYER}」部件框"
    )
    print(f"  [1] {out1.name}: {n1} 条（自动过滤历史旧版 {superseded_rows_count} 条）")
    print(f"  [2] {out2.name}: {n2} 条全量下料公式记录")
    print(f"  [3] {out3.name}: {n3} 行部件加工记录")
    print(f"  [4] {out4.name}: {n4} 行材料/索引汇总（材料已跨图层合并）")
    print(f"  [5] {out5.name}: {n5} 条体检提醒记录")


def main() -> None:
    if len(sys.argv) > 1:
        files = [Path(arg) for arg in sys.argv[1:] if arg.lower().endswith(".dxf")]
    else:
        files = sorted(Path(__file__).resolve().parent.glob("*.dxf"))

    if not files:
        print("未找到 .dxf 文件。请将 .dxf 放在脚本同级目录，或命令行传入路径：")
        print("  python export_factory_csv.py 你的图纸.dxf")
        return

    for p in files:
        if p.exists():
            process_dxf(p)
        else:
            print(f"[跳过] 文件不存在: {p}")


if __name__ == "__main__":
    main()
