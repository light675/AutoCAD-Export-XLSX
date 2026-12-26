# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从 CSV 或已解析的 DXF 生成可打印的报价、汇总、明细台账与图纸清单。"""

from __future__ import annotations

import json
import re
import sys
from io import BytesIO
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.series import SeriesLabel
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.image import Image as XLImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Font

from drawing.quote_template import LEDGER, RATES, imported_rates, rate_formula
from drawing.quote_template import PRINT as QUOTE
from drawing.reports import CABINET_NUMBERS, EXTRA_REPORTS
from drawing.revisions.frame_sheet import TITLE as FRAME_DIFF
from drawing.revisions.frame_sheet import write_frame_changes
from quote_data import ACTIONS, UNITS, date_value, number, prepare_lines, read_csv
from review_groups import REVIEW, write_review
from workbook_style import (
    AMBER,
    AREA,
    BLUE,
    CNY,
    COUNT,
    ERROR,
    GOLD,
    HEAD_ROW,
    INK,
    INPUT,
    MINT,
    MIST,
    MONEY,
    MUTED,
    PAPER,
    RED,
    RULE,
    TEAL,
    TEXT,
    WARN,
    display_width,
    fill,
    height_for,
    link,
    numeric_format,
    put,
    setup,
    span,
    table_header,
    validate,
    widths,
)

SUMMARY = "汇总与看板"
DATA_START = 10
PRINT_WIDTHS = (6, 16, 24, 9.5, 9.5, 8, 8, 11, 7, 12, 14, 14, 9, 32)
DEFAULT_CONFIG = {
    "quote_title": "全屋定制产品报价表",
    "factory_name": "",
    "factory_phone_boss": "",
    "factory_addr": "",
    "craft_text": "产品规格以毫米为单位，金额以人民币元为单位。",
    "hw_note": "",
    "mat_note": "",
    "pay_terms": "",
    "bank_name": "",
    "bank_acct": "",
    "bank_holder": "",
    "logo_filename": "company_logo.png",
    "brand_fallback_text": "",
}


def load_config(folder: Path):
    base = Path(__file__).resolve().parent
    cfg = dict(DEFAULT_CONFIG)
    # 只加载工具目录或当前工作目录下的配置，不从陌生图纸读取配置。
    for path in dict.fromkeys([base / "quote_config.json", Path.cwd() / "quote_config.json"]):
        if path.is_file():
            try:
                values = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(values, dict):
                    raise ValueError("配置须为 JSON 对象")
                cfg.update({k: str(v) for k, v in values.items() if k in cfg and v is not None})
                base = path.parent
                break
            except (OSError, ValueError) as exc:
                print(f"[警告] 读取 {path.name} 失败，使用默认值。{exc}")
    logo = Path(cfg["logo_filename"])
    for location in (base, folder):
        if (location / logo).is_file():
            return cfg, location / logo
    return cfg, None


def short_label(value, limit=80):
    if display_width(value) <= limit:
        return value
    return value[: max(1, (limit - 12) // 2)] + "…见台账"


def write_rates(ws, lines, prices=None):
    """按大类及单位一次填价。单行已有单价或手工改价优先。"""
    defaults = imported_rates(lines)
    categories = sorted({line.category for line in lines})
    dims = (24,) + (14,) * len(UNITS) + (14,)
    widths(ws, dims)
    last = len(dims)
    ws.sheet_properties.tabColor = BLUE
    ws.row_dimensions[1].height = 36
    ws.row_dimensions[2].height = 26
    ws.row_dimensions[3].height = 24
    ws.row_dimensions[4].height = 29
    span(ws, 1, 1, last - 2, "分类单价（元）", bg=INK, color=PAPER, bold=True, size=15, indent=1)
    link(span(ws, 1, last - 1, last, "返回报价表", bg=MINT, align="center"), QUOTE, "I10")
    span(
        ws,
        2,
        1,
        last,
        "按构件大类和计费单位填写通用单价。留空表示未定价，填写 0 表示免费。",
        color=INK,
        bg=MINT,
        indent=1,
    )
    span(
        ws,
        3,
        1,
        last,
        "同类中有不同材质或工艺时，请在报价页 J 列单独改价。单行改价后不再跟随此表。",
        color=MUTED,
        indent=1,
        bottom=GOLD,
    )
    for col, name in enumerate(("构件大类", *UNITS, "明细行数"), 1):
        put(ws, 4, col, name, bg=TEAL, color=PAPER, bold=True, align="center", separator=PAPER)
    category_rows = {}
    for r, label in enumerate(categories, 5):
        category_rows[label] = r
        ws.row_dimensions[r].height = 31
        bg = MIST if r % 2 else PAPER
        put(ws, r, 1, label, bg=bg, color=INK, bold=True, bottom=RULE)
        for c in range(2, last):
            put(
                ws,
                r,
                c,
                defaults.get((label, UNITS[c - 2]), (prices or {}).get(UNITS[c - 2])),
                bg=INPUT if r % 2 else "F5FAFF",
                color=BLUE,
                align="right",
                fmt=MONEY,
                separator=PAPER,
                bottom=RULE,
            )
        put(
            ws,
            r,
            last,
            sum(line.category == label for line in lines),
            fmt=COUNT,
            align="right",
            indent=1,
            bg=bg,
            bottom=RULE,
        )
    end = 4 + len(categories)
    validate(ws, [f"B5:H{end}"])
    setup(ws, f"A1:I{end}", one_page=True)
    return category_rows


def row_quantity(row: int) -> str:
    """H 只负责单位换算。计入范围由 M 控制，保留待核行的参考量。"""
    r = row
    return (
        f'=IF(OR(COUNT(G{r})=0,G{r}<=0),"核件数",'
        f'IF(I{r}="平方",IF(OR(COUNT(D{r}:E{r})<>2,MIN(D{r}:E{r})<=0),"核尺寸",D{r}*E{r}*G{r}/1000000),'
        f'IF(I{r}="米",IF(OR(COUNT(D{r})=0,D{r}<=0),"核长度",D{r}*G{r}/1000),'
        f'IF(OR(I{r}="件",I{r}="套",I{r}="个",I{r}="项",I{r}="车"),G{r},"核单位"))))'
    )


def row_amount(row: int) -> str:
    r = row
    return (
        f'=IF(M{r}<>"计入","",IF(COUNT(H{r})=0,"待核",'
        f'IF(COUNT(J{r})=0,"待填价",IF(J{r}<0,"核单价",ROUND(H{r}*J{r},2)))))'
    )


def group_amount(first, last):
    selected = f'COUNTIF(M{first}:M{last},"计入")'
    return f'=IF({selected}=0,"",IF(COUNT(K{first}:K{last})<{selected},"待补全",SUM(K{first}:K{last})))'


def fee_amount(row):
    return (
        f'=IF(J{row}="","",IF(OR(COUNT(H{row},J{row})<>2,H{row}<0,J{row}<0),"待补全",ROUND(H{row}*J{row},2)))'
    )


def prepare_logo(logo_path, width=156, height=72):
    """将标志居中并限制实际嵌入的像素，不在工作簿中附带原图或 EXIF 等信息。"""
    from PIL import Image, ImageOps

    with Image.open(logo_path) as original:
        if original.width * original.height > 30_000_000:
            raise ValueError("公司标志不能超过 3000 万像素。")
        picture = ImageOps.exif_transpose(original).convert("RGBA")
    canvas = Image.new("RGBA", (width * 3, height * 3), (255, 255, 255, 0))
    ratio = min((width - 22) * 3 / picture.width, (height - 12) * 3 / picture.height)
    small = picture.resize(
        (max(1, round(picture.width * ratio)), max(1, round(picture.height * ratio))),
        getattr(Image, "Resampling", Image).LANCZOS,
    )
    canvas.paste(small, ((canvas.width - small.width) // 2, (canvas.height - small.height) // 2))
    stream = BytesIO()
    canvas.save(stream, format="PNG")
    stream.seek(0)
    image = XLImage(stream)
    image.width, image.height = width, height
    return image


def write_heading(ws, cfg, logo_path, source, lines, end, grand):
    widths(ws, PRINT_WIDTHS)
    ws.sheet_properties.tabColor = INK
    ws.sheet_view.zoomScale = 85
    for row, ht in enumerate([24, 31, 23, 23, 23, 23, 25, 22, 20], 1):
        ws.row_dimensions[row].height = ht
    logo = None
    if logo_path:
        try:
            logo = prepare_logo(logo_path)
        except (OSError, ImportError, ValueError) as exc:
            print(f"[警告] Logo 不可用，使用文字。{exc}")
    brand = cfg["brand_fallback_text"]
    if logo or brand:
        span(
            ws,
            1,
            1,
            2,
            None if logo else brand,
            rows=2,
            color=TEAL,
            size=11,
            bold=True,
            align="center",
            wrap=True,
        )
        if logo:
            ws.add_image(logo, "A1")
    title_col = 3 if logo or brand else 1
    if display_width(cfg["quote_title"]) > (43 if title_col == 3 else 55):
        ws.row_dimensions[2].height = 57
    span(
        ws,
        1,
        title_col,
        8,
        cfg["quote_title"],
        rows=2,
        bg=INK,
        color=PAPER,
        bold=True,
        size=18,
        indent=1,
        wrap=True,
    )
    span(ws, 1, 9, 11, "本次报价（元）", bg=TEAL, color=PAPER, align="center", bold=True)
    span(
        ws,
        2,
        9,
        11,
        f"=K{grand}",
        formula=True,
        fmt=CNY,
        bg=TEAL,
        color=PAPER,
        size=14,
        bold=True,
        align="center",
    )
    link(span(ws, 1, 12, 14, "报价进度  ·  查看汇总", bg=MINT, align="center"), SUMMARY, "B2")
    progress = span(
        ws,
        2,
        12,
        14,
        f'="已计价 "&COUNT(K10:K{end})&" / "&COUNTIF(M10:M{end},"计入")&" 行    待核 "&COUNTIF(M10:M{end},"待核")&" 行"',
        formula=True,
        bg=MINT,
        color=INK,
        bold=True,
        align="center",
        wrap=True,
    )
    if REVIEW in ws.parent.sheetnames:
        link(progress, REVIEW, "A1")
    src = f"来源文件  {source.name}"
    if cfg.get("project"):
        src = f"项目  {cfg['project']}    {src}"
    span(ws, 3, 1, 8, src, color=MUTED, indent=1, bottom=GOLD, wrap=True)
    ws.row_dimensions[3].height = height_for(src, sum(PRINT_WIDTHS[:8]))
    days = sorted(
        {str(date_value(line.source.get("下单日期"))) for line in lines if line.source.get("下单日期")}
    )
    period = " 至 ".join(dict.fromkeys([days[0], days[-1]])) if days else "未标注"
    span(ws, 3, 9, 14, "下单日期  " + period, align="right", indent=1, bottom=GOLD, color=MUTED)
    clients = sorted({line.source["客户姓名"] for line in lines if line.source.get("客户姓名")})
    client = clients[0] if len(clients) == 1 else "多位客户，请分开核对" if clients else ""
    if not client:
        match = re.search(r"20\d{6}([^_]+?)图纸", source.stem)
        if match:
            client = match[1] + "（按文件名推断）"
    for r, (label, value, factory, field) in enumerate(
        [
            ("客户名称", cfg.get("customer") or client, "供货方", "factory_name"),
            ("联系电话", cfg.get("customer_phone", ""), "业务联系", "factory_phone_boss"),
            ("安装地址", cfg.get("address", ""), "工厂地址", "factory_addr"),
        ],
        4,
    ):
        for left, right, tag in ((1, 2, label), (8, 9, factory)):
            span(ws, r, left, right, tag, bg=MIST, color=INK, align="center", bold=True, bottom=RULE)
        for left, right, content in ((3, 7, value), (10, 14, cfg[field])):
            span(
                ws,
                r,
                left,
                right,
                content,
                color=BLUE if not content or left == 3 else TEXT,
                indent=1,
                bottom=RULE,
                wrap=True,
            )
            ws.row_dimensions[r].height = max(
                ws.row_dimensions[r].height, height_for(content, sum(PRINT_WIDTHS[left - 1 : right]) - 4)
            )
    craft = cfg["craft_text"]
    span(ws, 7, 1, 8, craft, bg=MINT, color=INK, indent=1, wrap=True)
    link(span(ws, 7, 9, 11, "按类别填单价", bg=MINT, align="center"), RATES, "B5")
    link(span(ws, 7, 12, 14, "查看台账  ·  待核和排除项不计价", bg=MINT, align="center"), LEDGER, "A4")
    ws.row_dimensions[7].height = height_for(craft, sum(PRINT_WIDTHS[:8]) - 5, minimum=26)
    headers = [
        (1, "序号"),
        (2, "部件编号"),
        (3, "部件名称"),
        (7, "件数"),
        (8, "计费量"),
        (9, "单位"),
        (10, "单价\n（元）"),
        (11, "金额\n（元）"),
        (12, "编号小计\n（元）"),
        (13, "处理"),
        (14, "工艺与核对事项"),
    ]
    for col, text in headers:
        span(
            ws,
            8,
            col,
            col,
            text,
            rows=2,
            bg=TEAL if col in (9, 10, 13) else INK,
            color=PAPER,
            bold=True,
            align="center",
            wrap=True,
            separator=PAPER,
        )
    span(ws, 8, 4, 6, "规格尺寸（mm）", bg=INK, color=PAPER, bold=True, align="center", separator=PAPER)
    for col, text in enumerate("长宽厚", 4):
        put(ws, 9, col, text, bg=TEAL, color=PAPER, bold=True, align="center", separator=PAPER)


def write_lines(ws, lines, end, category_rows, group_actions):
    cursor = DATA_START
    for idx, (_, group) in enumerate(groupby(lines, key=lambda line: line.key)):
        items = list(group)
        start = cursor
        last = start + len(items) - 1
        base = MIST if idx % 2 else PAPER
        # 短组保留纵向合并，长组逐行打印编号，翻页后仍能确认所属部件。
        merged = 1 < len(items) <= 3 and len(lines) <= 12
        for line in items:
            r = cursor
            cursor += 1
            top = "B3CDC3" if r == start else None
            code = line.code or line.frame or "未编号"
            remark = short_label(line.remark, 106)
            name = short_label(line.name, 90) or "待补名称"
            ws.row_dimensions[r].height = max(
                height_for(remark, PRINT_WIDTHS[13]),
                height_for(name, PRINT_WIDTHS[2]),
                height_for(code, PRINT_WIDTHS[1]),
                25,
            )
            put(ws, r, 1, r - DATA_START + 1, bg=base, top=top, color=MUTED, align="center")
            if not merged or r == start:
                span(
                    ws,
                    r,
                    2,
                    2,
                    code,
                    rows=len(items) if merged else 1,
                    top=top,
                    bg=base,
                    color=INK,
                    bold=True,
                    wrap=True,
                    align="center",
                )
            put(ws, r, 3, name, bg=base, top=top, wrap=True)
            for c, value in enumerate([*line.size, line.pieces], 4):
                put(ws, r, c, value, align="right", fmt=numeric_format(value), top=top, bg=base)
            put(ws, r, 8, row_quantity(r), formula=True, align="right", bg=base, fmt=AREA, top=top)
            put(ws, r, 9, line.unit, bg=INPUT, color=BLUE, align="center", top=top)
            linked = line.price is None and not line.source.get("单价")
            price = rate_formula(r, category_rows[line.category]) if linked else line.price
            put(ws, r, 10, price, formula=linked, bg=INPUT, color=BLUE, fmt=MONEY, align="right", top=top)
            put(ws, r, 11, row_amount(r), formula=True, bg=base, fmt=MONEY, align="right", top=top)
            if not merged or r == start:
                span(
                    ws,
                    r,
                    12,
                    12,
                    group_amount(start, last) if r == start else None,
                    formula=True,
                    rows=len(items) if merged else 1,
                    top=top,
                    bg=base,
                    color=INK,
                    fmt=MONEY,
                    align="right",
                    bold=True,
                )
            put(
                ws,
                r,
                13,
                group_actions.get(r, line.action),
                formula=r in group_actions,
                bg=INPUT,
                color=BLUE,
                align="center",
                top=top,
                bold=True,
            )
            put(ws, r, 14, remark, bg=base, color=MUTED, top=top, wrap=True)

    validate(ws, [f"I10:I{end}"], options=UNITS)
    validate(ws, [f"M10:M{end}"], options=ACTIONS)
    validate(ws, [f"D10:G{end}"], positive=True)
    validate(ws, [f"J10:J{end}"])
    for area, condition, bg, color in [
        (f"M10:N{end}", '$M10="待核"', WARN, AMBER),
        (f"M10:N{end}", '$M10="排除"', "EFEFEF", "6B7070"),
        (f"M10:M{end}", 'AND($M10<>"计入",$M10<>"待核",$M10<>"排除")', ERROR, RED),
        (f"H10:H{end}", "COUNT($H10)=0", ERROR, RED),
        (f"K10:K{end}", 'AND($M10="计入",COUNT($K10)=0)', WARN, AMBER),
    ]:
        ws.conditional_formatting.add(
            area, FormulaRule(formula=[condition], fill=fill(bg), font=Font(color=color))
        )


def area_formula(end):
    return f'=SUMIFS(H10:H{end},I10:I{end},"平方",M10:M{end},"计入")'


def extras_formula(first, last):
    return f'=IF(COUNTIF(K{first}:K{last},"待补全")>0,"待补全",SUM(K{first}:K{last}))'


def grand_formula(end):
    sub, fees = end + 1, end + 6
    return (
        f'=IF(COUNTIF(M10:M{end},"计入")+COUNTIF(M10:M{end},"待核")+COUNTIF(M10:M{end},"排除")'
        f'<ROWS(M10:M{end}),"核对处理列",IF(COUNTIF(M10:M{end},"计入")=0,"未选明细",'
        f'IF(COUNT(K{sub},K{fees})<2,"待补全",K{sub}+K{fees})))'
    )


def write_totals(ws, cfg, end):
    sub = end + 1
    first, last = sub + 1, sub + 4
    fees, grand = sub + 5, sub + 6
    ws.row_dimensions[sub].height = 30
    style = dict(bg=MINT, color=INK, bold=True, top=TEAL)
    span(ws, sub, 1, 7, "产品小计", indent=1, **style)
    put(
        ws,
        sub,
        8,
        area_formula(end),
        formula=True,
        fmt=AREA,
        align="right",
        **style,
    )
    span(ws, sub, 9, 10, "平方米", align="center", **style)
    span(ws, sub, 11, 12, group_amount(DATA_START, end), formula=True, fmt=CNY, align="right", **style)
    span(ws, sub, 13, 14, "仅统计计入行的面积和金额", align="center", **style)
    for i, (title, unit, qty, desc) in enumerate(
        [
            ("安装费", "平方", f"=H{sub}", "按计入的板件面积计算"),
            ("运输搬运费", "车", 1, "按实际车次结算"),
            ("补项 1", "项", None, "按需填写项目和数量"),
            ("补项 2", "项", None, "按需填写项目和数量"),
        ]
    ):
        r = first + i
        ws.row_dimensions[r].height = 25
        bg = MIST if i % 2 else PAPER
        span(ws, r, 1, 2, title, bg=bg, bold=True, indent=1)
        span(ws, r, 3, 7, desc, bg=bg, color=MUTED)
        put(
            ws,
            r,
            8,
            qty,
            formula=i == 0,
            bg=bg if i == 0 else INPUT,
            color=TEXT if i == 0 else BLUE,
            fmt=AREA if i == 0 else COUNT,
            align="right",
        )
        put(ws, r, 9, unit, bg=bg, align="center")
        put(ws, r, 10, bg=INPUT, color=BLUE, fmt=MONEY, align="right")
        span(ws, r, 11, 12, fee_amount(r), formula=True, fmt=MONEY, bg=bg, align="right")
        span(ws, r, 13, 14, "未填单价不收取", bg=bg, color=MUTED, align="center")
    validate(ws, [f"J{first}:J{last}", f"H{first + 1}:H{last}"])
    ws.row_dimensions[fees].height = 26
    span(ws, fees, 1, 10, "安装、运输及补项小计", bg=MINT, color=INK, bold=True, indent=1)
    span(
        ws,
        fees,
        11,
        12,
        extras_formula(first, last),
        formula=True,
        fmt=CNY,
        bg=MINT,
        bold=True,
        color=INK,
        align="right",
    )
    span(ws, fees, 13, 14, bg=MINT)
    ws.row_dimensions[grand].height = 36
    span(ws, grand, 1, 10, "本次报价合计（人民币元）", bg=INK, color=PAPER, bold=True, size=12, indent=1)
    span(
        ws,
        grand,
        11,
        12,
        grand_formula(end),
        formula=True,
        fmt=CNY,
        bg=INK,
        color=PAPER,
        bold=True,
        size=12,
        align="right",
    )
    span(
        ws,
        grand,
        13,
        14,
        f'=IF(COUNTIF(M10:M{end},"待核")>0,"仍有待核项目","")',
        formula=True,
        bg=INK,
        color="F3DBAA",
        bold=True,
        align="center",
    )
    foot = grand
    for label, key in [
        ("五金说明", "hw_note"),
        ("材料与工艺", "mat_note"),
        ("付款条款", "pay_terms"),
        ("开户银行", "bank_name"),
        ("开户账号", "bank_acct"),
        ("开户名称", "bank_holder"),
    ]:
        if not cfg[key]:
            continue
        foot += 1
        ws.row_dimensions[foot].height = height_for(cfg[key], sum(PRINT_WIDTHS[2:]) - 6, minimum=26)
        span(ws, foot, 1, 2, label, bg=MIST, bold=True, color=INK, bottom=RULE, align="center")
        span(ws, foot, 3, 14, cfg[key], bottom=RULE, wrap=True, indent=1)
    setup(ws, f"A1:N{foot}", freeze="C10", repeat="8:9")
    return grand


def write_ledger(ws, lines, source):
    headers = [
        "报价行",
        "下单日期",
        "构件大类",
        "部件编号",
        "图框 ID",
        "部件名称",
        "长 (mm)",
        "宽 (mm)",
        "厚 (mm)",
        "件数",
        "计费量",
        "单位",
        "单价（元）",
        "金额（元）",
        "处理",
        "工艺",
        "复核原因",
        "版本状态",
        "原始行",
        "数量来源",
        "图号或标题",
        "客户姓名",
        "产品要求",
        "布局",
        "文字图层",
        "文字 Handle",
        "图框 Handle",
        "识别来源",
    ]
    sizes = [
        12,
        16,
        20,
        17,
        17,
        26,
        12,
        12,
        12,
        10,
        13,
        10,
        15,
        16,
        11,
        40,
        30,
        26,
        48,
        20,
        26,
        18,
        32,
        13,
        20,
        22,
        18,
        18,
    ]
    table_header(
        ws,
        "部件明细台账",
        f"点击报价行定位到处理列。计费量、单价、金额和处理结果与报价页同步。    来源文件  {source.name}",
        headers,
        sizes,
        freeze=4,
        count=len(lines),
        title_end=15,
    )
    ws.sheet_view.zoomScale = 85
    for idx, line in enumerate(lines):
        r, quote_row = idx + HEAD_ROW + 1, DATA_START + idx
        raw = line.source
        bg = MIST if idx % 2 else PAPER
        # 锁定源行，台账重新排序后仍对应同一条报价明细。
        vals = [
            quote_row,
            date_value(raw.get("下单日期")),
            line.category,
            line.code,
            line.frame,
            line.name,
            *([None] * 9),
            raw.get("备注/工艺", ""),
            line.reason,
            raw.get("版本状态", ""),
            raw.get("原始行", ""),
            raw.get("数量来源", ""),
            raw.get("所属图号/标题", ""),
            raw.get("客户姓名", ""),
            raw.get("产品名称/总要求", ""),
            raw.get("布局", ""),
            raw.get("文字图层", ""),
            raw.get("文字Handle", ""),
            raw.get("图框Handle", ""),
            raw.get("识别来源", ""),
        ]
        height = 24
        for c, value in enumerate(vals, 1):
            is_formula = 7 <= c <= 15
            fmt = numeric_format(value)
            if is_formula:
                letter = "DEFGHIJKM"[c - 7]
                ref = f"'{QUOTE}'!${letter}${quote_row}"
                value = f'=IF({ref}="","",{ref})' if letter in "DEFGIJM" else f"={ref}"
                if c <= 10:
                    fmt = numeric_format([*line.size, line.pieces][c - 7])
                elif c == 11:
                    fmt = AREA
                elif c in (13, 14):
                    fmt = MONEY
            numeric = c in (7, 8, 9, 10, 11, 13, 14)
            align = "right" if numeric else "center" if c in (1, 2, 12, 15) else "left"
            cell = put(
                ws,
                r,
                c,
                value,
                formula=is_formula,
                fmt=fmt,
                bg=bg,
                align=align,
                wrap=not is_formula,
                color=INK if c in (4, 15) else TEXT,
            )
            if c == 1:
                link(cell, QUOTE, f"M{quote_row}")
            elif not is_formula:
                height = max(height, height_for(value, sizes[c - 1]))
        ws.row_dimensions[r].height = height
    last = HEAD_ROW + len(lines)
    ws.conditional_formatting.add(
        f"O5:Q{last}", FormulaRule(formula=['$O5="待核"'], fill=fill(WARN), font=Font(color=AMBER))
    )
    ws.print_area = f"A1:O{last}"


def write_summary(ws, lines, grand):
    widths(ws, (2, 22, 10, 11, 11, 15, 10, 18, 3, 16, 14, 17))
    ws.sheet_properties.tabColor = TEAL
    ws.row_dimensions[1].height = 7
    ws.row_dimensions[2].height = 34
    ws.row_dimensions[3].height = 22
    ws.row_dimensions[4].height = 7
    span(ws, 2, 2, 12, "报价汇总", color=INK, bottom=GOLD, bold=True, size=16)
    if REVIEW in ws.parent.sheetnames:
        link(span(ws, 3, 2, 2, "按图框分组复核"), REVIEW, "A1")
    else:
        span(ws, 3, 2, 2, SUMMARY, color=MUTED)
    link(span(ws, 3, 3, 4, "批量填单价", align="center"), RATES, "A1")
    if FRAME_DIFF in ws.parent.sheetnames:
        link(span(ws, 3, 5, 6, "对照图框差异", align="center"), FRAME_DIFF, "A1")
        link(span(ws, 3, 7, 8, "查看报价", align="center"), QUOTE, "A1")
    else:
        link(span(ws, 3, 5, 8, "查看报价与单价", align="center"), QUOTE, "A1")
    link(span(ws, 3, 10, 12, "筛选明细与复核原因", align="right"), LEDGER, "A1")
    first, last = HEAD_ROW + 1, HEAD_ROW + len(lines)

    def col(letter):
        return f"'{LEDGER}'!${letter}${first}:${letter}${last}"

    ws.row_dimensions[5].height, ws.row_dimensions[6].height = 23, 34
    for a, b, label, formula, fmt, bg, color in [
        (2, 3, "本次报价（元）", f"='{QUOTE}'!K{grand}", CNY, INK, PAPER),
        (4, 5, "已计价行", f"=COUNT({col('N')})", COUNT, MIST, INK),
        (6, 8, "计入但未计价", f'=COUNTIF({col("O")},"计入")-D6', COUNT, MINT, INK),
        (9, 10, "待核行", f'=COUNTIF({col("O")},"待核")', COUNT, MIST, INK),
        (11, 12, "排除行", f'=COUNTIF({col("O")},"排除")', COUNT, MINT, INK),
    ]:
        span(ws, 5, a, b, label, bg=bg, color=color, align="center")
        span(
            ws,
            6,
            a,
            b,
            formula,
            formula=True,
            fmt=fmt,
            color=color,
            bg=bg,
            align="center",
            bold=True,
            size=13,
        )
    for address in ("F6:H6", "I6:J6"):
        ws.conditional_formatting.add(
            address,
            FormulaRule(formula=[address[:2] + ">0"], fill=fill(WARN), font=Font(color=AMBER, bold=True)),
        )
    ws.row_dimensions[7].height = 12
    ws.row_dimensions[8].height = 25
    span(ws, 8, 2, 8, "构件分类", bg=MINT, color=INK, bold=True, indent=1)
    span(ws, 8, 10, 12, "费用明细（元）", bg=MINT, color=INK, bold=True, indent=1)
    ws.row_dimensions[9].height = 30
    for c, label in enumerate(
        ("构件大类", "全部行", "计入行", "待核行", "面积（㎡）", "套数", "金额（元）"), 2
    ):
        put(ws, 9, c, label, bg=INK, color=PAPER, bold=True, align="center", separator=PAPER)
    categories = sorted({line.category for line in lines})
    for r, category in enumerate(categories, 10):
        ws.row_dimensions[r].height = 24
        bg = MIST if r % 2 else PAPER
        put(ws, r, 2, category, bg=bg, color=INK)
        group = f"{col('C')},$B{r}"
        selected = f'{group},{col("O")},"计入"'
        for c, (formula, fmt) in enumerate(
            [
                (f"=COUNTIF({group})", COUNT),
                (f"=COUNTIFS({selected})", COUNT),
                (f'=COUNTIFS({group},{col("O")},"待核")', COUNT),
                (f'=SUMIFS({col("K")},{selected},{col("L")},"平方")', AREA),
                (f'=SUMIFS({col("K")},{selected},{col("L")},"套")', COUNT),
                (
                    f'=IF(D{r}=0,"",IF(COUNTIFS({selected},{col("N")},">=0")<D{r},"待补全",'
                    f"SUMIFS({col('N')},{selected})))",
                    MONEY,
                ),
            ],
            3,
        ):
            put(ws, r, c, formula, formula=True, fmt=fmt, bg=bg, align="right")
    total = 10 + len(categories)
    put(ws, total, 2, "产品合计", bg=MINT, color=INK, bold=True, top=TEAL)
    for c, letter in enumerate("CDEFGH", 3):
        formula = f"=SUM({letter}10:{letter}{total - 1})" if c < 8 else f"='{QUOTE}'!K{grand - 6}"
        put(
            ws,
            total,
            c,
            formula,
            formula=True,
            fmt=AREA if c == 6 else MONEY if c == 8 else COUNT,
            align="right",
            bold=True,
            bg=MINT,
            color=INK,
            top=TEAL,
        )
    ws.row_dimensions[total].height = 26

    for i, label in enumerate(
        ("产品材料", "安装费", "运输搬运费", "补项 1", "补项 2", "附加费小计", "本次报价")
    ):
        r = 9 + i
        ws.row_dimensions[r].height = max(ws.row_dimensions[r].height or 0, 24)
        bg = INK if i == 6 else MINT if i == 5 else MIST if i % 2 else PAPER
        color = PAPER if i == 6 else INK
        span(ws, r, 10, 11, label, bg=bg, color=color, bold=i >= 5, indent=1)
        put(
            ws,
            r,
            12,
            f"='{QUOTE}'!K{grand - 6 + i}",
            formula=True,
            fmt=MONEY,
            bg=bg,
            color=color,
            bold=i >= 5,
            align="right",
        )
    span(ws, 17, 10, 12, "面积、套数和金额仅含计入行。", color=MUTED, wrap=True)
    span(ws, 18, 10, 12, "计入行缺少单价时，合计显示待补全。", color=MUTED, wrap=True)
    for r in (17, 18):
        ws.row_dimensions[r].height = max(24, ws.row_dimensions[r].height or 0)

    top = max(20, total + 2)
    span(ws, top, 2, 12, "各类构件的计入与待核行数", bg=MINT, color=INK, bold=True, indent=1)
    ws.row_dimensions[top].height = 24
    chart = BarChart()
    chart.type = "col"
    chart.grouping = "stacked"
    chart.overlap = 100
    chart.gapWidth = 70
    chart.add_data(Reference(ws, min_col=4, max_col=5, min_row=9, max_row=total - 1), titles_from_data=True)
    chart.set_categories(Reference(ws, min_col=2, min_row=10, max_row=total - 1))
    for series, color, label in zip(chart.series, (TEAL, "D69B4A"), ("计入行", "待核行")):
        series.title = SeriesLabel(v=label)
        series.graphicalProperties.solidFill = color
        series.graphicalProperties.line.noFill = True
    chart.y_axis.scaling.min = 0
    if max(sum(line.category == name for line in lines) for name in categories) <= 8:
        chart.y_axis.majorUnit = 1
    chart.y_axis.numFmt = "0"
    chart.y_axis.majorGridlines.spPr = GraphicalProperties()
    chart.y_axis.majorGridlines.spPr.line.solidFill = "E7EFEC"
    chart.x_axis.majorGridlines = None
    chart.legend.position = "t"
    chart.graphical_properties = GraphicalProperties()
    chart.graphical_properties.line.noFill = True
    chart.anchor = TwoCellAnchor(_from=AnchorMarker(col=1, row=top), to=AnchorMarker(col=12, row=top + 11))
    ws.add_chart(chart)
    for r in range(top + 1, top + 12):
        ws.row_dimensions[r].height = 20
    setup(ws, f"B2:L{top + 11}", one_page=True)


# 各类独立清单的主要列置于左侧，保留原图位置以便回查。
REPORT_VIEWS = [
    (
        "index",
        "图纸目录",
        "按图纸序号排列，保留原图号和图幅。",
        {
            "序号": 11,
            "图号": 16,
            "图名": 38,
            "图幅": 12,
            "比例": 14,
            "布局": 13,
            "图层": 22,
            "文字Handle": 18,
        },
    ),
    (
        "materials",
        "材料表",
        "规格与使用部位从同一行文字识别，空白项请回图核对。",
        {
            "材料编号": 15,
            "材料名称": 25,
            "规格": 22,
            "使用部位/说明": 39,
            "等级": 12,
            "布局": 12,
            "图层": 20,
            "文字Handle": 18,
        },
    ),
    (
        "issues",
        "核查清单",
        "先核对冲突和漏解析，再核对数量与工艺。可按级别、编号或布局筛选。",
        {
            "级别": 23,
            "问题类型": 25,
            "对象/编号": 20,
            "详细说明": 52,
            "原始内容": 43,
            "布局": 13,
            "关联图框Handle": 21,
            "中心X": 16,
            "中心Y": 16,
            "来源表": 24,
        },
    ),
    (
        "outside",
        "框外候选",
        "这些尺寸没有匹配到图框，未计入报价。请按布局、图层和文字句柄核对。",
        {
            "部件编号": 17,
            "部件名称": 26,
            "长(mm)": 12,
            "宽(mm)": 12,
            "厚(mm)": 12,
            "数量": 11,
            "原始行": 40,
            "备注/工艺": 34,
            "布局": 13,
            "文字图层": 19,
            "文字Handle": 19,
            "图框中心X": 15,
            "图框中心Y": 15,
        },
    ),
    (
        "pairs",
        "二项尺寸核对",
        "按标注次序列出两项尺寸，不推断用途、方向或缺少的尺寸。未计入报价。",
        {
            "类别": 22,
            "尺寸一(mm)": 16,
            "尺寸二(mm)": 16,
            "标注数量": 13,
            "处理建议": 38,
            "原始标注": 44,
            "图框ID": 13,
            "布局": 13,
            "图层": 18,
            "文字Handle": 18,
            "X": 16,
            "Y": 16,
        },
    ),
    (
        "parts",
        "部件加工",
        "长度单位为毫米。近邻匹配的备注需要回图确认。",
        {
            "下单日期": 16,
            "短边(mm)": 15,
            "长边(mm)": 15,
            "数量": 11,
            "备注/文字": 40,
            "工艺标签": 24,
            "备注来源": 22,
            "所属图号/标题": 23,
            "是否含拆单公式": 19,
            "布局": 13,
            "轮廓位置": 15,
            "所属图框Handle": 20,
            "示例Handle(最多5个)": 33,
            "示例中心X": 16,
            "示例中心Y": 16,
        },
    ),
    (
        "blocks",
        "材料与索引",
        "数量是图块的标注次数，不能直接当作采购用量。",
        {
            "类别": 19,
            "编码/索引": 18,
            "名称/值": 44,
            "数量": 11,
            "布局": 13,
            "出现图层": 32,
            "图块名": 27,
            "比例/附加信息": 24,
        },
    ),
    (
        "references",
        "设备尺寸参考",
        "宽、深、高为设备或家具的外形标注，未计入板件报价。",
        {"原始标注": 44, "布局": 15, "图层": 28, "文字Handle": 18, "X": 16, "Y": 16},
    ),
    (
        "texts",
        "图纸文字",
        "未检测到可用的拆单表。以下文字保留原始坐标，可按布局和图层查找。",
        {"文字内容": 64, "布局": 15, "图层": 28, "来源": 14, "文字Handle": 20, "X": 16, "Y": 16},
    ),
    *(report.view() for report in EXTRA_REPORTS),
]
NUMERIC_FIELDS = {
    *CABINET_NUMBERS,
    "页码",
    "文字框",
    "低分行",
    "旋转",
    "纠偏",
    "像素宽",
    "像素高",
    "明细",
    "置信度",
    "左",
    "上",
    "右",
    "下",
    "尺寸一(mm)",
    "尺寸二(mm)",
    "标注数量",
    "数量",
    "长(mm)",
    "宽(mm)",
    "厚(mm)",
    "长边(mm)",
    "短边(mm)",
    "中心X",
    "中心Y",
    "X",
    "Y",
    "图框中心X",
    "图框中心Y",
    "示例中心X",
    "示例中心Y",
}


def write_native_table(wb, table, index, source):
    """通用表保留原列次序和文本编号，不把表格的内容当作工作簿公式执行。"""
    title = f"原生表 {index:02d}"
    ws = wb.create_sheet(title)
    rows = table.rows
    ncols = len(rows[0])
    subtitle = (
        f"{source.name}    布局 {table.layout}    图层 {table.anchor.layer}    句柄 {table.anchor.handle}"
    )
    if ncols > 1 and len(rows) > 1 and sum(bool(v) for v in rows[0]) == 1:
        title += "    " + next(v for v in rows[0] if v)
        rows = rows[1:]
    # 只有文字表头才提升为筛选标题。无表头或首行为数据时，所有行都留在正文。
    header = rows[0]
    if (
        len(rows) > 1
        and all(header)
        and len(set(header)) == ncols
        and all(re.search(r"[A-Za-z\u4e00-\u9fff]", val) and not re.search(r"\d", val) for val in header)
    ):
        rows = rows[1:]
    else:
        header = [f"列 {c + 1}" for c in range(ncols)]
    sizes = [
        min(
            46,
            max(14, 54 / ncols, display_width(header[c]) + 6, max(display_width(row[c]) for row in rows) + 4),
        )
        for c in range(ncols)
    ]
    table_header(ws, title, subtitle, header, sizes, count=len(rows))
    ws.row_dimensions[1].height = max(36, height_for(title, sum(sizes[:-2] or sizes) * 0.6))
    for i, row in enumerate(rows, HEAD_ROW + 1):
        ws.row_dimensions[i].height = max(height_for(val, width) for val, width in zip(row, sizes))
        for c, val in enumerate(row, 1):
            numeric = bool(
                re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", val)
                and len(val) < 16
                and not re.search(r"编号|序号|图号|编码|代号|电话|code|\bid\b", header[c - 1], re.I)
            )
            value = number(val) if numeric else val
            put(
                ws,
                i,
                c,
                value,
                bg=MIST if i % 2 == 0 else PAPER,
                color=INK if c == 1 else TEXT,
                align="right" if numeric else "left",
                fmt=numeric_format(value),
                wrap=True,
            )


def write_reports(wb, tables, source):
    for index, table in enumerate(tables.native_tables, 1):
        write_native_table(wb, table, index, source)
    for key, title, subtitle, columns in REPORT_VIEWS:
        rows = getattr(tables, key)
        if key == "materials":
            rows = sorted(rows, key=lambda item: item["材料编号"])
        if not rows:
            continue
        ws = wb.create_sheet(title)
        if key == "issues":
            ws.sheet_properties.tabColor = GOLD
        labels = [k.replace("图框中心", "标注") if key == "outside" else k for k in columns]
        table_header(
            ws,
            title,
            f"{subtitle}    来源文件  {source.name}",
            labels,
            list(columns.values()),
            count=len(rows),
        )
        for i, item in enumerate(rows):
            row = HEAD_ROW + 1 + i
            height = 25
            for c, (field, width) in enumerate(columns.items(), 1):
                val = item.get(field, "")
                if field == "下单日期":
                    val = date_value(val)
                elif field in NUMERIC_FIELDS:
                    val = number(val)
                bg = MIST if i % 2 else PAPER
                fg = INK if c == 1 else TEXT
                if field == "置信度" and val is not None and val < 0.85:
                    bg, fg = WARN, AMBER
                if field == "级别":
                    if val.startswith("高"):
                        bg, fg = ERROR, RED
                    elif val.startswith("中"):
                        bg, fg = WARN, AMBER
                align = (
                    "right"
                    if field in NUMERIC_FIELDS
                    else "center"
                    if field in {"序号", "图幅", "比例", "等级", "下单日期", "布局"}
                    else "left"
                )
                put(
                    ws,
                    row,
                    c,
                    val,
                    fmt="0.0%" if field == "置信度" else numeric_format(val),
                    bold=c == 1,
                    color=fg,
                    bg=bg,
                    wrap=True,
                    align=align,
                )
                height = max(height, height_for(val, width))
            ws.row_dimensions[row].height = height


def save_workbook(wb, path: Path):
    # 如果目标正在 Excel 中打开，保留已有文件。
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as handle:
        temp = Path(handle.name)
    try:
        wb.save(temp)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def create_workbook(source: Path, rows: list[dict], path: Path, *, tables=None, project=None):
    lines = prepare_lines(rows)
    wb = Workbook()
    wb.remove(wb.active)
    if lines:
        if project is None:
            cfg, logo = load_config(source.resolve().parent)
        else:
            # 桌面版只采用用户在界面里确认的内容，避免误带其他项目的品牌或付款条款。
            cfg = {**DEFAULT_CONFIG, **project.quote_config()}
            logo = Path(project.logo) if project.logo else None
        quote, summary, ledger = [wb.create_sheet(name) for name in (QUOTE, SUMMARY, LEDGER)]
        last = DATA_START + len(lines) - 1
        category_rows = write_rates(wb.create_sheet(RATES), lines, project.prices if project else None)
        group_actions = write_review(wb, lines, DATA_START, QUOTE)
        write_lines(quote, lines, last, category_rows, group_actions)
        grand = write_totals(quote, cfg, last)
        write_heading(quote, cfg, logo, source, lines, last, grand)
        from drawing.print_layout import paginate

        paginate(quote, DATA_START, last)
        write_ledger(ledger, lines, source)
        write_frame_changes(wb, lines, DATA_START, QUOTE)
        write_summary(summary, lines, grand)
    if tables is not None:
        write_reports(wb, tables, source)
        if tables.cabinet is not None:
            from drawing.cabinet.report import dashboard

            dashboard(wb, tables.cabinet, source, project)
            if not lines:
                wb.move_sheet("三维结构概览", offset=1 - len(wb.sheetnames))
    if project is not None and tables is not None:
        from desktop_checks import write_project_sheet

        write_project_sheet(wb, project, source, tables, lines)
    if not wb.worksheets:
        raise ValueError("没有可以写入的记录")
    wb.calculation.calcMode = "auto"
    wb.calculation.fullCalcOnLoad = True
    wb.active = 0
    save_workbook(wb, path)
    print(f"[完成] {path}（{len(wb.worksheets)} 张工作表）")
    return path


def quote_name(path: Path):
    stem = re.sub(r"_(?:1_最新定稿下料表|2_全量下料明细_含历史|1_拆单下料表)$", "", path.stem)
    return stem + "_定制产品报价表.xlsx"


def convert_csv_to_xlsx(csv_path: Path, out_path: Path | None = None) -> Path | None:
    rows = read_csv(csv_path)
    if not rows:
        print(f"[跳过] 无数据行（空表） {csv_path.name}")
        return None
    return create_workbook(csv_path, rows, out_path or csv_path.with_name(quote_name(csv_path)))


def main(argv=None) -> int:
    from export_cli import run

    return run("xlsx", argv)


if __name__ == "__main__":
    sys.exit(main())
