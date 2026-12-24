"""
将 export_factory_csv.py 导出的「*_1_最新定稿下料表.csv」一键生成
PDF 打印风格定制产品报价表 Excel（.xlsx）

特点：
  1. 自动按「部件编号」分组（无编号行按「图框ID」分组），合并产品名称与编号总报价
  2. 保留模板顶部「客户信息 / 工厂信息 / 表面工艺」、双层表头「规格尺寸(长/宽/厚)」及底部「安装费 / 运输搬运费 / 补项 / 五金说明 / 付款条款 / 开户信息」
  3. 全表动态 Excel 公式：数量(长*宽*件数/1e6)、金额合计、编号总报价、小计、总金额
  4. 自动识别冲突/待复尺/疑似整柜外廓/无编号重复框并标琥珀色提醒，不误计入
  5. 支持通过本地 quote_config.json 配置厂名、联系方式、收款账号及品牌 Logo（不纳入 Git 版本控制）
  6. 附带「汇总与看板」工作表（含动态公式与图表）+「明细台账（可筛选）」工作表 + A4 横向打印设置

安装依赖：pip install openpyxl pandas
运行方式：
  python csv_to_quote_xlsx.py 示例图纸_1_最新定稿下料表.csv
  python csv_to_quote_xlsx.py                         # 自动查找同级目录 *_1_最新定稿下料表.csv
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import openpyxl
import pandas as pd
from openpyxl.chart import BarChart, Reference
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

# ================= 默认占位配置（可在本地 quote_config.json 中覆盖） =================
DEFAULT_CONFIG = {
    "quote_title": "全屋定制产品报价表",
    "factory_name": "XX木制品厂（请填写）",
    "factory_phone_boss": "电话：待填写　　负责人：待填写",
    "factory_addr": "地址：待填写",
    "craft_text": "产品信息（规格：mm）　　　【　　　产品表面工艺：木蜡油（请按实际确认）　　　】",
    "hw_note": "包含常规门铰、导轨、普通灯带，不包含其他功能五金（按实际合同调整）",
    "mat_note": "材料与涂装工艺说明（请按实际合同填写）",
    "pay_terms": "其他备注：定金、复尺下单、发货前付款及验收尾款条款（请按本项目实际合同确认）",
    "bank_name": "待填写（开户银行）",
    "bank_acct": "待填写（开户账号）",
    "bank_holder": "待填写（开户名称）",
    "logo_filename": "company_logo.png",
    "brand_fallback_text": "定制品牌\nCustom Brand",
}


def _load_quote_config() -> dict[str, str]:
    cfg = dict(DEFAULT_CONFIG)
    candidates = [
        Path(__file__).resolve().parent / "quote_config.json",
        Path.cwd() / "quote_config.json",
    ]
    for p in candidates:
        if p.exists():
            try:
                user_cfg = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(user_cfg, dict):
                    cfg.update({k: str(v) for k, v in user_cfg.items() if v is not None})
                break
            except Exception as exc:
                print(f"[警告] 读取配置文件 {p.name} 失败，使用默认占位配置: {exc}")
    return cfg


_CFG = _load_quote_config()
QUOTE_TITLE = _CFG["quote_title"]
FACTORY_NAME = _CFG["factory_name"]
FACTORY_PHONE_BOSS = _CFG["factory_phone_boss"]
FACTORY_ADDR = _CFG["factory_addr"]
CRAFT_TEXT = _CFG["craft_text"]
HW_NOTE = _CFG["hw_note"]
MAT_NOTE = _CFG["mat_note"]
PAY_TERMS = _CFG["pay_terms"]
BANK_NAME = _CFG["bank_name"]
BANK_ACCT = _CFG["bank_acct"]
BANK_HOLDER = _CFG["bank_holder"]
LOGO_FILENAME = _CFG["logo_filename"]
BRAND_FALLBACK_TEXT = _CFG["brand_fallback_text"]
# ===============================================================

FONT_NAME = "Microsoft YaHei"
C_DARK = "3E2F26"
C_SUB = "EFE6DC"
C_BAND = "FAF7F2"
C_WHITE = "FFFFFF"
C_TAUPE = "E5DACB"
C_AMBER_BG = "FFF4E0"
C_AMBER_TXT = "92400E"
C_INPUT_BG = "F4F8FD"
C_INPUT_TXT = "1D4ED8"
C_SAGE_BG = "EEF3EF"
C_BORDER = "C8BEB3"
C_BORDER_DK = "4A3728"
C_TEXT = "231F1D"
C_MUTED = "6B5F57"

thin = Side(style="thin", color=C_BORDER)
thin_dk = Side(style="thin", color=C_BORDER_DK)
med_dk = Side(style="medium", color=C_BORDER_DK)
double_dk = Side(style="double", color=C_BORDER_DK)

border_cell = Border(left=thin, right=thin, top=thin, bottom=thin)
border_hdr = Border(left=thin_dk, right=thin_dk, top=med_dk, bottom=thin_dk)
border_subhdr = Border(left=thin_dk, right=thin_dk, top=thin_dk, bottom=med_dk)
border_total = Border(left=thin_dk, right=thin_dk, top=thin_dk, bottom=double_dk)
border_box = Border(left=thin_dk, right=thin_dk, top=thin_dk, bottom=thin_dk)

fill_dark = PatternFill("solid", fgColor=C_DARK)
fill_sub = PatternFill("solid", fgColor=C_SUB)
fill_band = PatternFill("solid", fgColor=C_BAND)
fill_white = PatternFill("solid", fgColor=C_WHITE)
fill_taupe = PatternFill("solid", fgColor=C_TAUPE)
fill_amber = PatternFill("solid", fgColor=C_AMBER_BG)
fill_input = PatternFill("solid", fgColor=C_INPUT_BG)
fill_sage = PatternFill("solid", fgColor=C_SAGE_BG)

font_title = Font(name=FONT_NAME, size=18, bold=True, color=C_DARK)
font_hdr = Font(name=FONT_NAME, size=10, bold=True, color="FFFFFF")
font_subhdr = Font(name=FONT_NAME, size=9.5, bold=True, color=C_DARK)
font_body = Font(name=FONT_NAME, size=9, color=C_TEXT)
font_bold = Font(name=FONT_NAME, size=9, bold=True, color=C_TEXT)
font_input = Font(name=FONT_NAME, size=9, color=C_INPUT_TXT)
font_amber = Font(name=FONT_NAME, size=8.5, color=C_AMBER_TXT)
font_muted = Font(name=FONT_NAME, size=8.5, color=C_MUTED)
font_total = Font(name=FONT_NAME, size=11, bold=True, color=C_DARK)

al_c = Alignment(horizontal="center", vertical="center", wrap_text=True)
al_l = Alignment(horizontal="left", vertical="center", wrap_text=True)
al_r = Alignment(horizontal="right", vertical="center", wrap_text=True)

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


def s_val(val) -> str:
    if pd.isna(val):
        return ""
    return str(val).strip()


def to_num_or_none(val):
    if pd.isna(val):
        return None
    try:
        fv = float(val)
        return int(fv) if fv.is_integer() else fv
    except Exception:
        return s_val(val) or None


def get_prefix_label(code: str) -> str:
    if not code:
        return "无编号组件"
    m = re.match(r"^[A-Za-z]+", code)
    if not m:
        return "其他"
    return PREFIX_MAP.get(m.group(0).upper(), "其他")


def guess_client_name(csv_path: Path, df: pd.DataFrame) -> str:
    if "客户姓名" in df.columns:
        names = [s_val(x) for x in df["客户姓名"].dropna().unique() if s_val(x)]
        if names:
            return names[0]
    m = re.search(r"20\d{6}([^_]+?)图纸", csv_path.stem)
    if m:
        return m.group(1)
    return "待填写"


def convert_csv_to_xlsx(csv_path: Path, out_path: Path | None = None) -> Path | None:
    df = pd.read_csv(csv_path)
    required = ["部件名称", "长(mm)", "宽(mm)", "厚(mm)", "数量"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"CSV 缺少必需列: {missing}，请传入 export_factory_csv.py 生成的下料表 CSV")

    if df.empty:
        print(f"[跳过] 无数据行（空表）: {csv_path.name}")
        return None

    if out_path is None:
        base_name = re.sub(r"_1_最新定稿下料表|_2_全量下料明细_含历史|_1_拆单下料表", "", csv_path.stem)
        out_path = csv_path.with_name(f"{base_name}_定制产品报价表.xlsx")

    # 决定分组键：有编号按「部件编号」；无编号按「图框ID」
    def make_group_key(row) -> tuple[int, str]:
        code = s_val(row.get("部件编号", ""))
        fid = s_val(row.get("图框ID", ""))
        if code:
            return (0, code)
        return (1, f"无编号-{fid or '未分组'}")

    work = df.copy()
    work["_gkey_tuple"] = work.apply(make_group_key, axis=1)
    work["_sort_ord"] = work["_gkey_tuple"].apply(lambda x: x[0])
    work["_gkey"] = work["_gkey_tuple"].apply(lambda x: x[1])
    work["_date_str"] = work["下单日期"].apply(lambda x: s_val(x).replace(".0", "")) if "下单日期" in work.columns else ""
    work = work.sort_values(["_sort_ord", "_gkey", "_date_str"]).reset_index(drop=True)

    client_name = guess_client_name(csv_path, work)
    wb = openpyxl.Workbook()

    # ---------------- Sheet 1: 报价表（打印版） ----------------
    ws1 = wb.active
    ws1.title = "报价表（打印版）"
    col_widths = {
        "A": 5.8, "B": 31.0, "C": 18.0, "D": 10.5, "E": 10.5, "F": 8.5,
        "G": 7.0, "H": 10.5, "I": 6.5, "J": 10.5, "K": 11.5, "L": 12.5, "M": 26.0,
    }
    for cl, w in col_widths.items():
        ws1.column_dimensions[cl].width = w

    ws1.row_dimensions[1].height = 24
    ws1.row_dimensions[2].height = 22
    ws1.row_dimensions[3].height = 18
    ws1.merge_cells("A1:B3")
    ws1.merge_cells("C1:K2")
    ws1.merge_cells("L1:M2")
    ws1.merge_cells("C3:K3")
    ws1.merge_cells("L3:M3")
    for rr in range(1, 4):
        for cc in range(1, 14):
            ws1.cell(rr, cc).fill = fill_white
            if rr == 3:
                ws1.cell(rr, cc).border = Border(bottom=Side(style="medium", color="C6A27B"))

    ws1["C1"].value = QUOTE_TITLE
    ws1["C1"].font = font_title
    ws1["C1"].alignment = al_c
    ws1["C3"].value = f"来源文件：{csv_path.name}（蓝色格子填写单价后自动计算金额）"
    ws1["C3"].font = font_muted
    ws1["C3"].alignment = al_c
    ws1["L1"].value = "报价状态：草稿待确认"
    ws1["L1"].font = Font(name=FONT_NAME, size=9.5, bold=True, color=C_AMBER_TXT)
    ws1["L1"].fill = fill_amber
    ws1["L1"].alignment = al_c
    ws1["L3"].value = "总【 打印自动 】页，第【 自动 】页"
    ws1["L3"].font = font_muted
    ws1["L3"].alignment = al_c

    base_dir = Path(__file__).resolve().parent if "__file__" in globals() else Path.cwd()
    logo_path = base_dir / LOGO_FILENAME
    if not logo_path.exists():
        logo_path = csv_path.resolve().parent / LOGO_FILENAME
    if logo_path.exists():
        try:
            logo = XLImage(str(logo_path))
            logo.height = 76
            logo.width = int(76 * 1.046)
            ws1.add_image(logo, "B1")
        except Exception:
            ws1["A1"].value = BRAND_FALLBACK_TEXT
            ws1["A1"].font = Font(name=FONT_NAME, size=13, bold=True, color="B89166")
            ws1["A1"].alignment = al_c
    else:
        ws1["A1"].value = BRAND_FALLBACK_TEXT
        ws1["A1"].font = Font(name=FONT_NAME, size=13, bold=True, color="B89166")
        ws1["A1"].alignment = al_c

    # Info Box
    for rr in (4, 5, 6):
        ws1.row_dimensions[rr].height = 21
    ws1.merge_cells("A4:A6")
    ws1["A4"].value = "客户\n信息"
    ws1["A4"].font = font_subhdr
    ws1["A4"].fill = fill_sub
    ws1["A4"].alignment = al_c
    ws1.merge_cells("B4:G4"); ws1["B4"].value = f"客户名称：{client_name}（联系人待填）"
    ws1.merge_cells("B5:G5"); ws1["B5"].value = "联系电话：待填写"
    ws1.merge_cells("B6:G6"); ws1["B6"].value = "安装地址：待填写"
    for rr in (4, 5, 6):
        ws1.cell(rr, 2).font = font_amber
        ws1.cell(rr, 2).alignment = al_l
        for cc in range(2, 8):
            ws1.cell(rr, cc).fill = fill_amber

    ws1.merge_cells("H4:H6")
    ws1["H4"].value = "工厂\n信息"
    ws1["H4"].font = font_subhdr
    ws1["H4"].fill = fill_sub
    ws1["H4"].alignment = al_c
    ws1.merge_cells("I4:M4"); ws1["I4"].value = FACTORY_NAME
    ws1.merge_cells("I5:M5"); ws1["I5"].value = FACTORY_PHONE_BOSS
    ws1.merge_cells("I6:M6"); ws1["I6"].value = FACTORY_ADDR
    for rr in (4, 5, 6):
        ws1.cell(rr, 9).font = Font(name=FONT_NAME, size=9.5, bold=(rr == 4), color=C_TEXT)
        ws1.cell(rr, 9).alignment = al_l
        for cc in range(9, 14):
            ws1.cell(rr, cc).fill = fill_band
    for rr in (4, 5, 6):
        for cc in range(1, 14):
            ws1.cell(rr, cc).border = border_box

    ws1.row_dimensions[7].height = 22
    ws1.merge_cells("A7:M7")
    ws1["A7"].value = CRAFT_TEXT
    ws1["A7"].font = font_subhdr
    ws1["A7"].alignment = al_c
    for cc in range(1, 14):
        ws1.cell(7, cc).fill = fill_sub
        ws1.cell(7, cc).border = border_box

    ws1.row_dimensions[8].height = 21
    ws1.row_dimensions[9].height = 20
    for rng_s, lbl in [
        ("A8:A9", "序号"), ("B8:B9", "产品名称"), ("C8:C9", "分类"), ("D8:F8", "规格尺寸 (mm)"),
        ("G8:G9", "件数"), ("H8:H9", "数量"), ("I8:I9", "单位"), ("J8:J9", "单价\n(手填)"),
        ("K8:K9", "金额合计"), ("L8:L9", "编号总报价"), ("M8:M9", "备注 / 状态"),
    ]:
        ws1.merge_cells(rng_s)
        ws1[rng_s.split(":")[0]].value = lbl
    ws1["D9"].value = "长"
    ws1["E9"].value = "宽"
    ws1["F9"].value = "厚"
    for rr in (8, 9):
        for cc in range(1, 14):
            c = ws1.cell(rr, cc)
            c.fill = fill_dark
            c.font = font_hdr
            c.alignment = al_c
            c.border = border_hdr if rr == 8 else border_subhdr

    DATA_START = 10
    cur_r = DATA_START
    flat_rows = []
    group_items = list(work.groupby(["_sort_ord", "_gkey"], sort=False))

    for g_idx, ((_ord, gkey), grp) in enumerate(group_items):
        grp = grp.reset_index(drop=True)
        r0 = cur_r
        r1 = cur_r + len(grp) - 1
        code = s_val(grp.loc[0, "部件编号"]) if "部件编号" in grp.columns else ""
        first_name = s_val(grp.loc[0, "部件名称"])
        if code:
            display_name = f"{code} {first_name}" if len(grp) == 1 else f"{code} 组件"
            if len(grp) > 1 and first_name:
                # 尝试去掉「/ 弧板」之类子件后缀保留主名
                base_n = first_name.split(" / ")[0]
                if len(base_n) <= 14:
                    display_name = f"{code} {base_n}"
        else:
            dt = s_val(grp.loc[0, "_date_str"])
            display_name = f"{gkey}" + (f" ({dt})" if dt else "")

        grp_fill = fill_white if g_idx % 2 == 0 else fill_band
        pref_lbl = get_prefix_label(code)

        for offset, row in grp.iterrows():
            dr = r0 + offset
            L = to_num_or_none(row.get("长(mm)"))
            W = to_num_or_none(row.get("宽(mm)"))
            T = to_num_or_none(row.get("厚(mm)"))
            qty_cnt = to_num_or_none(row.get("数量"))
            item_type = s_val(row.get("类别", "板件/线条"))
            ver_status = s_val(row.get("版本状态", ""))
            dup_group = s_val(row.get("重复组/核查组", ""))
            dedup_tip = s_val(row.get("去重建议", ""))
            proc_note = s_val(row.get("备注/工艺", ""))
            dt_str = s_val(row.get("_date_str", ""))
            flag_str = s_val(row.get("疑似待复核/提示", ""))

            is_cabinet = (item_type == "疑似整柜外廓")
            is_warn = any(
                k in (ver_status + dedup_tip + flag_str)
                for k in ("冲突", "待核", "疑重复", "复尺", "预长", "待定", "待确定", "错字", "同名")
            )

            unit = "套" if is_cabinet else "平方"
            if is_cabinet:
                row_status = "整柜按套"
                rf = fill_sage
            elif "冲突" in ver_status or "待核" in ver_status or "疑重复" in dedup_tip:
                row_status = "冲突/重复待核"
                rf = fill_amber
            elif flag_str:
                row_status = "含复尺/提示"
                rf = fill_amber
            else:
                row_status = "正常可报价(平方)"
                rf = grp_fill

            remarks = []
            if dt_str:
                remarks.append(dt_str)
            if dup_group:
                remarks.append(dup_group)
            if "重复" in dedup_tip or "冲突" in ver_status or "同名" in ver_status:
                remarks.append(dedup_tip or ver_status)
            if flag_str:
                remarks.append(flag_str)
            if proc_note:
                remarks.append(proc_note[:30] + ("…" if len(proc_note) > 30 else ""))
            remark_str = " | ".join(remarks)

            ws1.cell(dr, 1, offset + 1)
            if offset == 0:
                ws1.cell(dr, 2, display_name)
            ws1.cell(dr, 3, s_val(row.get("部件名称", "")))
            ws1.cell(dr, 4, L)
            ws1.cell(dr, 5, W)
            ws1.cell(dr, 6, T)
            ws1.cell(dr, 7, qty_cnt)
            if unit == "平方":
                ws1.cell(
                    dr, 8,
                    f'=IF(OR(D{dr}="",E{dr}="",G{dr}="",NOT(ISNUMBER(D{dr})),NOT(ISNUMBER(E{dr})),NOT(ISNUMBER(G{dr}))),"",D{dr}*E{dr}*G{dr}/1000000)',
                )
            else:
                ws1.cell(dr, 8, f'=IF(ISNUMBER(G{dr}),G{dr},"")')
            ws1.cell(dr, 9, unit)
            ws1.cell(dr, 10, None)
            ws1.cell(dr, 11, f'=IF(OR(H{dr}="",J{dr}=""),"",ROUND(H{dr}*J{dr},2))')
            if offset == 0:
                ws1.cell(dr, 12, f'=IF(COUNT(K{r0}:K{r1})=0,"",SUM(K{r0}:K{r1}))')
            ws1.cell(dr, 13, remark_str)

            ws1.row_dimensions[dr].height = 20 if len(remark_str) < 28 else 26
            for cc in range(1, 14):
                cell = ws1.cell(dr, cc)
                cell.border = Border(left=thin, right=thin, top=thin_dk if offset == 0 else thin, bottom=thin)
                cell.fill = rf
                cell.font = font_amber if (is_warn and cc in (1, 13)) else font_body
                cell.alignment = al_c if cc in (1, 9) else (al_l if cc in (2, 3, 13) else al_r)
            for dc in (4, 5, 6, 7):
                if isinstance(ws1.cell(dr, dc).value, (int, float)):
                    ws1.cell(dr, dc).number_format = "#,##0.##"
            ws1.cell(dr, 8).number_format = "0.000" if unit == "平方" else "#,##0"
            ws1.cell(dr, 10).number_format = "#,##0.00"
            ws1.cell(dr, 10).fill = fill_input
            ws1.cell(dr, 10).font = font_input
            ws1.cell(dr, 11).number_format = "#,##0.00"
            if offset == 0:
                ws1.cell(dr, 12).number_format = "#,##0.00"
            ws1.cell(dr, 13).font = font_amber if is_warn else font_muted

            flat_rows.append({
                "tab1_row": dr,
                "prefix_label": pref_lbl,
                "code": code,
                "bname": display_name,
                "cat": s_val(row.get("部件名称", "")),
                "L": L, "W": W, "T": T, "pieces": qty_cnt, "unit": unit,
                "status": row_status, "date": dt_str, "remark": remark_str,
            })

        if r1 > r0:
            ws1.merge_cells(start_row=r0, start_column=2, end_row=r1, end_column=2)
            ws1.merge_cells(start_row=r0, start_column=12, end_row=r1, end_column=12)
            ws1.cell(r0, 2).fill = grp_fill
            ws1.cell(r0, 12).fill = grp_fill
            ws1.cell(r0, 2).alignment = al_l
            ws1.cell(r0, 12).alignment = al_r
            for rr_m in range(r0, r1 + 1):
                ws1.cell(rr_m, 2).border = Border(left=thin, right=thin, top=thin_dk if rr_m == r0 else thin, bottom=thin)
                ws1.cell(rr_m, 12).border = Border(left=thin, right=thin, top=thin_dk if rr_m == r0 else thin, bottom=thin)
        ws1.cell(r0, 2).font = font_bold if pref_lbl.startswith("G") else font_body
        ws1.cell(r0, 12).font = font_bold
        cur_r = r1 + 1

    DATA_END = cur_r - 1
    if DATA_END >= DATA_START:
        dv_unit = DataValidation(type="list", formula1='"平方,件,套,个,米,项,车"', allow_blank=True)
        ws1.add_data_validation(dv_unit)
        dv_unit.add(f"I{DATA_START}:I{DATA_END}")

    # Footer Summary Rows
    fr_sub = cur_r
    ws1.row_dimensions[fr_sub].height = 24
    ws1.merge_cells(f"A{fr_sub}:G{fr_sub}")
    ws1.cell(fr_sub, 1, f"产品材料小计（共 {len(group_items)} 组，左侧H列为平方合计）").font = font_bold
    ws1.cell(fr_sub, 1).alignment = al_r
    ws1.cell(fr_sub, 8, f'=SUMIF(I{DATA_START}:I{DATA_END},"平方",H{DATA_START}:H{DATA_END})').number_format = "0.000"
    ws1.cell(fr_sub, 8).font = font_bold; ws1.cell(fr_sub, 8).alignment = al_r
    ws1.cell(fr_sub, 9, "平方").alignment = al_c; ws1.cell(fr_sub, 9).font = font_bold
    ws1.cell(fr_sub, 11, f"=SUM(K{DATA_START}:K{DATA_END})").number_format = "#,##0.00"
    ws1.cell(fr_sub, 11).font = font_bold; ws1.cell(fr_sub, 11).alignment = al_r
    ws1.cell(fr_sub, 12, f"=K{fr_sub}").number_format = "#,##0.00"
    ws1.cell(fr_sub, 12).font = font_bold; ws1.cell(fr_sub, 12).alignment = al_r
    ws1.cell(fr_sub, 13, "含待核行，下单前请筛选").font = font_muted; ws1.cell(fr_sub, 13).alignment = al_l
    for cc in range(1, 14):
        ws1.cell(fr_sub, cc).fill = fill_taupe
        ws1.cell(fr_sub, cc).border = border_box

    fees = [
        ("安装费", "按平方计（可改）", f"=H{fr_sub}", "平方", "参考模板：200元/㎡"),
        ("运输搬运费", "整车搬运", 1, "车", "参考模板：1200元/车"),
        ("补项 1", "补运费 / 门套调整", None, "项", "按需填写"),
        ("补项 2", "补灯带 / 导轨差价", None, "项", "按需填写"),
    ]
    fee_start = fr_sub + 1
    for i, (nm, ct, qt, un, nt) in enumerate(fees):
        er = fee_start + i
        ws1.row_dimensions[er].height = 21
        ws1.cell(er, 1, i + 1).alignment = al_c
        ws1.cell(er, 2, nm).alignment = al_l; ws1.cell(er, 2).font = font_bold
        ws1.cell(er, 3, ct).alignment = al_l
        ws1.cell(er, 8, qt).number_format = "0.000" if un == "平方" else "#,##0.###"
        ws1.cell(er, 8).alignment = al_r
        ws1.cell(er, 9, un).alignment = al_c
        ws1.cell(er, 10, None).number_format = "#,##0.00"
        ws1.cell(er, 11, f'=IF(OR(H{er}="",J{er}=""),"",ROUND(H{er}*J{er},2))').number_format = "#,##0.00"
        ws1.cell(er, 11).alignment = al_r
        ws1.cell(er, 13, nt).alignment = al_l
        for cc in range(1, 14):
            ws1.cell(er, cc).fill = fill_white if i % 2 == 0 else fill_band
            ws1.cell(er, cc).border = border_cell
            if cc not in (2, 10, 13):
                ws1.cell(er, cc).font = font_body
        ws1.cell(er, 10).fill = fill_input; ws1.cell(er, 10).font = font_input
        ws1.cell(er, 13).font = font_muted
    fee_end = fee_start + len(fees) - 1

    hw_r = fee_end + 1
    ws1.merge_cells(f"A{hw_r}:J{hw_r}")
    ws1.cell(hw_r, 1, HW_NOTE).font = font_body; ws1.cell(hw_r, 1).alignment = al_l
    ws1.merge_cells(f"K{hw_r}:L{hw_r}")
    ws1.cell(hw_r, 11, f"=SUM(K{fee_start}:K{fee_end})").number_format = "#,##0.00"
    ws1.cell(hw_r, 11).font = font_bold; ws1.cell(hw_r, 11).alignment = al_r
    ws1.cell(hw_r, 13, "安装/运输/补项小计").font = font_muted; ws1.cell(hw_r, 13).alignment = al_l
    for cc in range(1, 14):
        ws1.cell(hw_r, cc).fill = fill_sub; ws1.cell(hw_r, cc).border = border_box

    mat_r = hw_r + 1
    ws1.merge_cells(f"A{mat_r}:M{mat_r}")
    ws1.cell(mat_r, 1, MAT_NOTE).font = font_body; ws1.cell(mat_r, 1).alignment = al_l
    for cc in range(1, 14):
        ws1.cell(mat_r, cc).fill = fill_white; ws1.cell(mat_r, cc).border = border_box

    gt_r = mat_r + 1
    ws1.row_dimensions[gt_r].height = 28
    ws1.merge_cells(f"A{gt_r}:J{gt_r}")
    ws1.cell(gt_r, 1, "报价总金额（人民币 元，含产品材料 + 安装 + 运输 + 补项）").font = font_total
    ws1.cell(gt_r, 1).alignment = al_r
    ws1.merge_cells(f"K{gt_r}:L{gt_r}")
    ws1.cell(gt_r, 11, f"=K{fr_sub}+K{hw_r}").number_format = "¥#,##0.00"
    ws1.cell(gt_r, 11).font = Font(name=FONT_NAME, size=12, bold=True, color=C_DARK)
    ws1.cell(gt_r, 11).alignment = al_r
    ws1.cell(gt_r, 13, "单价填完后自动汇总").font = font_muted; ws1.cell(gt_r, 13).alignment = al_c
    for cc in range(1, 14):
        ws1.cell(gt_r, cc).fill = fill_taupe; ws1.cell(gt_r, cc).border = border_total

    pt_r = gt_r + 1
    ws1.row_dimensions[pt_r].height = 42
    ws1.merge_cells(f"A{pt_r}:M{pt_r}")
    ws1.cell(pt_r, 1, PAY_TERMS).font = font_body; ws1.cell(pt_r, 1).alignment = al_l
    for cc in range(1, 14):
        ws1.cell(pt_r, cc).fill = fill_band; ws1.cell(pt_r, cc).border = border_box

    for bi, (blbl, bval) in enumerate([("开户银行：", BANK_NAME), ("开户账号：", BANK_ACCT), ("开户名称：", BANK_HOLDER)]):
        br = pt_r + 1 + bi
        ws1.row_dimensions[br].height = 20
        ws1.merge_cells(f"A{br}:B{br}"); ws1.merge_cells(f"C{br}:M{br}")
        ws1.cell(br, 1, blbl).font = font_bold; ws1.cell(br, 1).alignment = al_r
        ws1.cell(br, 3, bval).font = Font(name=FONT_NAME, size=10, bold=(bi == 1), color=C_DARK)
        ws1.cell(br, 3).alignment = al_l
        for cc in range(1, 14):
            ws1.cell(br, cc).fill = fill_white; ws1.cell(br, cc).border = border_box

    ws1.freeze_panes = "A10"
    ws1.page_setup.orientation = ws1.ORIENTATION_LANDSCAPE
    ws1.page_setup.paperSize = ws1.PAPERSIZE_A4
    ws1.sheet_properties.pageSetUpPr.fitToPage = True
    ws1.page_setup.fitToWidth = 1
    ws1.page_setup.fitToHeight = 0
    ws1.print_title_rows = "8:9"
    ws1.oddFooter.right.text = "总 &N 页，第 &P 页"

    # ---------------- Sheet 2: 汇总与看板 ----------------
    ws2 = wb.create_sheet("汇总与看板")
    ws2.views.sheetView[0].showGridLines = False
    for cl, w in {"A": 2.5, "B": 18, "C": 12, "D": 14, "E": 14, "F": 14, "G": 14, "H": 14, "I": 14, "J": 2.5}.items():
        ws2.column_dimensions[cl].width = w

    ws2.merge_cells("B2:I2")
    ws2.row_dimensions[2].height = 32
    ws2["B2"].value = f"{client_name} 定制报价 — 自动汇总看板"
    ws2["B2"].font = Font(name=FONT_NAME, size=14, bold=True, color="FFFFFF")
    ws2["B2"].fill = fill_dark
    ws2["B2"].alignment = Alignment(horizontal="left", vertical="center", indent=1)

    # ---------------- Sheet 3: 明细台账（可筛选） ----------------
    ws3 = wb.create_sheet("明细台账（可筛选）")
    h3 = ["对应报价表行", "下单日期", "构件大类", "部件编号", "产品名称", "分类", "长(mm)", "宽(mm)", "厚(mm)",
          "件数", "数量(联动)", "单位", "单价(联动)", "金额合计(联动)", "报价状态", "备注"]
    ws3.append(h3)
    for cc in range(1, len(h3) + 1):
        c = ws3.cell(1, cc); c.fill = fill_dark; c.font = font_hdr; c.alignment = al_c; c.border = border_hdr
    for i, rec in enumerate(flat_rows, start=2):
        tr = rec["tab1_row"]
        ws3.cell(i, 1, tr)
        ws3.cell(i, 2, rec["date"])
        ws3.cell(i, 3, rec["prefix_label"])
        ws3.cell(i, 4, rec["code"])
        ws3.cell(i, 5, rec["bname"])
        ws3.cell(i, 6, rec["cat"])
        ws3.cell(i, 7, rec["L"])
        ws3.cell(i, 8, rec["W"])
        ws3.cell(i, 9, rec["T"])
        ws3.cell(i, 10, rec["pieces"])
        ws3.cell(i, 11, f"='报价表（打印版）'!H{tr}")
        ws3.cell(i, 12, f"='报价表（打印版）'!I{tr}")
        ws3.cell(i, 13, f"=IF('报价表（打印版）'!J{tr}=\"\",\"\",'报价表（打印版）'!J{tr})")
        ws3.cell(i, 14, f"=IF('报价表（打印版）'!K{tr}=\"\",\"\",'报价表（打印版）'!K{tr})")
        ws3.cell(i, 15, rec["status"])
        ws3.cell(i, 16, rec["remark"])
        rf = fill_amber if ("待核" in rec["status"] or "提示" in rec["status"]) else (fill_white if i % 2 == 0 else fill_band)
        for cc in range(1, 17):
            cell = ws3.cell(i, cc); cell.fill = rf; cell.font = font_body; cell.border = border_cell
            cell.alignment = al_c if cc in (1, 2, 12, 15) else (al_r if cc in (7, 8, 9, 10, 11, 13, 14) else al_l)
        ws3.cell(i, 11).number_format = "0.000"
        ws3.cell(i, 13).number_format = "#,##0.00"
        ws3.cell(i, 14).number_format = "#,##0.00"
    for cl, w in {"A": 11, "B": 11, "C": 16, "D": 12, "E": 28, "F": 18, "G": 10, "H": 10, "I": 8,
                  "J": 7, "K": 11, "L": 6, "M": 11, "N": 12, "O": 15, "P": 30}.items():
        ws3.column_dimensions[cl].width = w
    FLAT_END = len(flat_rows) + 1
    ws3.freeze_panes = "A2"
    ws3.auto_filter.ref = f"A1:P{FLAT_END}"

    # Fill Sheet 2 KPI & Tables
    kpis = [
        (4, "B", "C", "分组数", len(group_items), '#,##0 "组"', fill_white),
        (4, "D", "E", "明细总行数", len(flat_rows), '#,##0 "行"', fill_white),
        (4, "F", "G", "总面积（含待核）", f"=SUMIF('报价表（打印版）'!I{DATA_START}:I{DATA_END},\"平方\",'报价表（打印版）'!H{DATA_START}:H{DATA_END})", '0.000 "㎡"', fill_white),
        (4, "H", "I", "报价总金额（元）", f"='报价表（打印版）'!K{gt_r}", "¥#,##0.00", fill_taupe),
    ]
    for r_top, c1, c2, lbl, val, nf, bg in kpis:
        ws2.row_dimensions[r_top].height = 18; ws2.row_dimensions[r_top + 1].height = 28
        ws2.merge_cells(f"{c1}{r_top}:{c2}{r_top}"); ws2.merge_cells(f"{c1}{r_top+1}:{c2}{r_top+1}")
        ws2[f"{c1}{r_top}"].value = lbl; ws2[f"{c1}{r_top}"].font = font_muted; ws2[f"{c1}{r_top}"].alignment = al_c
        ws2[f"{c1}{r_top+1}"].value = val; ws2[f"{c1}{r_top+1}"].font = Font(name=FONT_NAME, size=13, bold=True, color=C_DARK)
        ws2[f"{c1}{r_top+1}"].alignment = al_c; ws2[f"{c1}{r_top+1}"].number_format = nf
        for rr in (r_top, r_top + 1):
            for cc in range(openpyxl.utils.column_index_from_string(c1), openpyxl.utils.column_index_from_string(c2) + 1):
                ws2.cell(rr, cc).fill = bg; ws2.cell(rr, cc).border = border_box

    ws2.merge_cells("B7:F7"); ws2["B7"].value = "按构件大类汇总（动态联动）"; ws2["B7"].font = font_subhdr; ws2["B7"].fill = fill_sub
    for idx, hh in enumerate(["构件大类", "行数", "可算面积(㎡)", "套数", "待核/提示行"], start=2):
        c = ws2.cell(8, idx, hh); c.fill = fill_dark; c.font = font_hdr; c.alignment = al_c; c.border = border_hdr
    present_prefs = sorted({r["prefix_label"] for r in flat_rows})
    for i, pl in enumerate(present_prefs, start=9):
        ws2.cell(i, 2, pl).alignment = al_l
        ws2.cell(i, 3, f"=COUNTIF('明细台账（可筛选）'!C2:C{FLAT_END},B{i})").number_format = "#,##0"
        ws2.cell(i, 4, f"=SUMIFS('明细台账（可筛选）'!K2:K{FLAT_END},'明细台账（可筛选）'!C2:C{FLAT_END},B{i},'明细台账（可筛选）'!L2:L{FLAT_END},\"平方\")").number_format = "0.000"
        ws2.cell(i, 5, f"=SUMIFS('明细台账（可筛选）'!K2:K{FLAT_END},'明细台账（可筛选）'!C2:C{FLAT_END},B{i},'明细台账（可筛选）'!L2:L{FLAT_END},\"套\")").number_format = "#,##0"
        ws2.cell(i, 6, f"=COUNTIFS('明细台账（可筛选）'!C2:C{FLAT_END},B{i},'明细台账（可筛选）'!O2:O{FLAT_END},\"*待核*\")+COUNTIFS('明细台账（可筛选）'!C2:C{FLAT_END},B{i},'明细台账（可筛选）'!O2:O{FLAT_END},\"*提示*\")").number_format = "#,##0"
        for cc in range(2, 7):
            ws2.cell(i, cc).fill = fill_white if i % 2 == 1 else fill_band
            ws2.cell(i, cc).border = border_cell
            ws2.cell(i, cc).font = font_body
            if cc >= 3:
                ws2.cell(i, cc).alignment = al_r

    end_p = 8 + len(present_prefs)
    ch = BarChart()
    ch.type = "bar"
    ch.title = "各构件大类面积（㎡）"
    ch.add_data(Reference(ws2, min_col=4, min_row=8, max_row=end_p), titles_from_data=True)
    ch.set_categories(Reference(ws2, min_col=2, min_row=9, max_row=end_p))
    ch.series[0].graphicalProperties.solidFill = "B08962"
    ch.legend = None
    ch.width = 16.0
    ch.height = 10.0
    ws2.add_chart(ch, "G7")

    wb.save(out_path)
    print(f"[完成] 已生成: {out_path.name}（{len(group_items)} 组 / {len(flat_rows)} 行明细）")
    return out_path


def main() -> None:
    if len(sys.argv) > 1:
        files = [Path(a) for a in sys.argv[1:] if a.lower().endswith(".csv")]
    else:
        here = Path(__file__).resolve().parent
        files = sorted(here.glob("*_1_最新定稿下料表.csv"))
        if not files:
            files = sorted(here.glob("*_1_拆单下料表.csv"))

    if not files:
        print("未找到 *_1_最新定稿下料表.csv。请传入 CSV 路径：")
        print("  python csv_to_quote_xlsx.py 示例图纸_1_最新定稿下料表.csv")
        return

    for f in files:
        if f.exists():
            convert_csv_to_xlsx(f)
        else:
            print(f"[跳过] 文件不存在: {f}")


if __name__ == "__main__":
    main()
