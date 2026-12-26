# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""三维检查与现有图纸工作簿衔接。保留来源、假设、数值公差以及定位到板件的结果。"""

from __future__ import annotations

from collections import Counter
from io import BytesIO
from pathlib import Path

from drawing.files import publish_copy

from .checks import Report, check_assembly
from .exchange import panel_rows
from .model import Assembly


def attach(tables, assembly: Assembly, options=None):
    from export_factory_csv import add_issue

    if not assembly.panels:
        for msg in assembly.notes:
            add_issue(tables.issues, "提示-三维范围", "部分对象未参与三维检查", msg)
        return
    try:
        report = check_assembly(assembly, options)
    except ValueError as exc:
        add_issue(tables.issues, "中-三维范围", "未完成三维核查", str(exc))
        return
    attach_report(tables, report)


def attach_report(tables, report: Report):
    from export_factory_csv import add_issue

    tables.cabinet = report
    tables.panels = list(panel_rows(report.assembly))
    names = {(p.group, p.code): p.name for p in report.assembly.panels}
    for finding in report.findings:
        ids = "、".join(finding.parts)
        raw = " / ".join(names[finding.group, code] for code in finding.parts[:8])
        tables.geometry.append(
            {
                "级别": finding.severity,
                "核查项目": finding.rule,
                "柜号": finding.group,
                "关联板件": ids,
                "名称": raw,
                "读数": round(finding.value, 4) if finding.value is not None else "",
                "单位": finding.unit if finding.value is not None else "",
                "说明": finding.detail,
            }
        )
        add_issue(
            tables.issues,
            f"{finding.severity}-三维检查",
            finding.rule,
            finding.detail,
            obj=ids,
            layout=finding.group,
            raw=raw,
        )
        tables.issues[-1]["来源表"] = "三维问题"
    for joint in report.joints:
        tables.contacts.append(
            {
                "柜号": joint.group,
                "板件 A": joint.a,
                "板件 B": joint.b,
                "名称 A": names[joint.group, joint.a],
                "名称 B": names[joint.group, joint.b],
                "面间隙(mm)": round(joint.gap, 6),
                "接触面积(mm²)": round(joint.patch.area, 4),
                "A 指向 B 的法向": " / ".join(f"{v:.4f}" for v in joint.normal),
            }
        )

    def reading(value):
        return round(value, 6) if value is not None else ""

    for item in report.travel:
        tables.door_travel.append(
            {
                "柜号": item.group,
                "门板": item.door,
                "铰链": {"left": "左", "right": "右", "": "未指定"}[item.hinge],
                "检查终点(°)": item.limit,
                "结果": item.status,
                "障碍板件": item.obstacle,
                "进入(°)": reading(item.entry),
                "离开(°)": reading(item.exit),
                "实测(°)": reading(item.witness),
                "穿入(mm)": reading(item.depth),
                "未决对象": item.uncertain,
            }
        )
    tables.geometry_notes = [{"序号": i, "检查说明": text} for i, text in enumerate(report.notes, 1)]
    for note in report.assembly.notes:
        if not report.assembly.inferred:
            add_issue(tables.issues, "提示-三维范围", "三维检查范围", note)
            tables.issues[-1]["来源表"] = "检查条件"


def _image(ws, report, group):
    from openpyxl.drawing.image import Image as SheetImage

    from .render import render

    panels = report.assembly.groups()[group]
    has_interior = any(p.kind != "door" for p in panels)
    marks = {c: f.severity for f in reversed(report.findings) if f.group == group for c in f.parts}
    view = render(panels, 900, 744, marks=marks, show_doors=not has_interior)
    stream = BytesIO()
    view.image.save(stream, format="PNG")
    stream.seek(0)
    obj = SheetImage(stream)
    obj.width = 450
    obj.height = 372
    ws.add_image(obj, "A6")


def dashboard(wb, report: Report, source: Path, project=None):
    from workbook_style import (
        AMBER,
        INK,
        MINT,
        MIST,
        PAPER,
        RED,
        RULE,
        TEAL,
        TEXT,
        height_for,
        link,
        setup,
        span,
        widths,
    )

    ws = wb.create_sheet("三维结构概览")
    ws.sheet_properties.tabColor = TEAL
    ws.sheet_view.zoomScale = 85
    widths(ws, [12, 12, 12, 12, 12, 12, 4, 12, 12, 12, 12, 12, 12])
    assembly = report.assembly
    groups = assembly.groups()
    counts = Counter(f.severity for f in report.findings)
    first_group = report.findings[0].group if report.findings else next(iter(groups))
    source_label = ("参数推演" if assembly.inferred else "坐标模型") + "  /  " + assembly.origin
    meta = "    ".join(
        x
        for x in (
            getattr(project, "company", ""),
            getattr(project, "project", ""),
            getattr(project, "customer", ""),
            source.name,
        )
        if x
    )
    span(ws, 1, 1, 13, "柜体三维结构核查", size=18, bg=INK, color=PAPER, bold=True, indent=1)
    ws.row_dimensions[1].height = 42
    span(ws, 2, 1, 13, meta, bg=MIST, color=TEXT, indent=1, wrap=True)
    ws.row_dimensions[2].height = height_for(meta, 144, minimum=26)
    for i, (label, value, color) in enumerate(
        (
            ("柜体分组", len(groups), INK),
            ("板件数量", len(assembly.panels), TEAL),
            ("重点核查", counts["高"], RED),
            ("建议核对", counts["中"], AMBER),
        )
    ):
        start = 1 + i * 3 + (i > 1)
        span(ws, 3, start, start + 2, label, bg=MINT if i % 2 == 0 else MIST, align="center", color=INK)
        span(
            ws,
            4,
            start,
            start + 2,
            value,
            bg=MINT if i % 2 == 0 else MIST,
            color=color,
            bold=True,
            size=16,
            align="center",
        )
    ws.row_dimensions[3].height = 24
    ws.row_dimensions[4].height = 30
    ws.row_dimensions[5].height = 26
    span(ws, 5, 1, 6, f"{first_group}  /  内部视图", bg=TEAL, color=PAPER, bold=True, indent=1)
    span(ws, 5, 8, 13, "检查依据与覆盖范围", bg=INK, color=PAPER, bold=True, indent=1)
    _image(ws, report, first_group)
    opt = report.options
    cells = [
        ("数据来源", source_label),
        ("板件接触", f"{len(report.joints)} 组面接触，候选对 {report.pairs} 组"),
        ("干涉 / 间隙", f"允许穿入 {opt.tolerance:g} mm，接触间隙 ≤ {opt.joint_gap:g} mm"),
        ("接触面积", f"最小 {opt.min_contact:g} mm²，忽略点、棱接触"),
        ("参考跨度", f"{opt.max_span:g} mm" if opt.max_span else "不限制"),
        (
            "门缝 / 开启",
            f"参考门缝 {opt.door_gap:g} mm，"
            + (f"已标铰链检查至 {opt.max_opening:g}°" if opt.swing else "未查开门"),
        ),
        ("柜体外廓", f"{len(assembly.limits)} / {len(groups)} 组已指定边界"),
    ]
    for r, (name, value) in enumerate(cells, 6):
        span(ws, r, 8, 9, name, bg=MIST, color=TEAL, bold=True, align="center", bottom=RULE)
        span(ws, r, 10, 13, value, bg=PAPER, color=TEXT, wrap=True, indent=1, bottom=RULE)
        ws.row_dimensions[r].height = height_for(value, 45, minimum=36)
    for r in range(13, 16):
        ws.row_dimensions[r].height = 28
    note = (
        "仅对当前假设板位进行几何检查。详见「检查条件」，请与实际加工图核对。"
        if assembly.inferred
        else "仅覆盖导入成功的矩形板件。红色代表重点核查，橙色代表建议核对。"
    )
    span(ws, 13, 8, 13, note, bg=MINT, wrap=True, color=INK, bold=True, indent=1, rows=2)
    span(ws, 15, 8, 13, "坐标约定  X 宽度  /  Y 深度  /  Z 高度  ·  mm", bg=MIST, align="center", color=TEAL)
    span(ws, 16, 1, 13, "优先核对的问题", bg=INK, color=PAPER, bold=True, indent=1)
    ws.row_dimensions[16].height = 27
    for i in range(3):
        r = i + 17
        ws.row_dimensions[r].height = 30
        if i < len(report.findings):
            f = report.findings[i]
            label = f"{f.group}  ·  {f.rule}  ·  {'、'.join(f.parts[:4])}"
            span(
                ws,
                r,
                1,
                6,
                label,
                bg=MIST,
                bold=True,
                color=RED if f.severity == "高" else AMBER,
                wrap=True,
                indent=1,
            )
            span(ws, r, 7, 13, f.detail, bg=PAPER, wrap=True, color=TEXT, indent=1)
            ws.row_dimensions[r].height = max(height_for(label, 65), height_for(f.detail, 73, minimum=31))
        elif i == 0:
            span(
                ws,
                r,
                1,
                13,
                "当前规则未发现异常。请结合图纸、五金及安装条件进一步确认。",
                bg=MIST,
                color=TEAL,
                indent=1,
            )
    for name, a, b in (
        ("三维板件", 1, 3),
        ("三维问题", 4, 5),
        ("接触关系", 6, 8),
        ("开门轨迹", 9, 10),
        ("检查条件", 11, 13),
    ):
        if name in wb.sheetnames:
            link(span(ws, 20, a, b, name, align="center", bg=MINT, separator=PAPER), name, "A1")
    ws.row_dimensions[20].height = 26
    span(
        ws,
        21,
        1,
        13,
        "本页用于几何复核。未验算承载力、连接件强度、抗倾覆或安装安全，仍需专业复核。",
        color=TEXT,
        bg=MIST,
        align="center",
        wrap=True,
    )
    ws.row_dimensions[21].height = 28
    setup(ws, "A1:M21", one_page=True)


def export_workbook(report: Report, target: Path, project=None):
    from openpyxl import Workbook

    from csv_to_quote_xlsx import save_workbook, write_reports
    from export_factory_csv import ExportTables

    def writer(path):
        tables = ExportTables()
        attach_report(tables, report)
        wb = Workbook()
        wb.remove(wb.active)
        write_reports(wb, tables, target)
        dashboard(wb, report, target, project)
        wb.move_sheet("三维结构概览", offset=1 - len(wb.sheetnames))
        wb.active = 0
        save_workbook(wb, path)

    return publish_copy(target, writer)
