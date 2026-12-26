# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""下料、实测和交叉核验工作簿。数据取自两次读取，项目资料只用于补充来源。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import ceil
from pathlib import Path

from openpyxl import Workbook, load_workbook

import workbook_style as S
from drawing.files import publish_copy

from .evidence import Review, audit_id
from .inspection import TOLERANCE, Audit, Reading
from .plan import Plan, fmt

STATES = {
    "一致": (S.MINT, S.TEAL),
    "差异": (S.ERROR, S.RED),
    "需复核": (S.WARN, S.AMBER),
    "未复核": (S.MIST, S.MUTED),
    "提示": (S.WARN, S.AMBER),
    "未测量": (S.WARN, S.AMBER),
    "异常": (S.ERROR, S.RED),
    "结论冲突": (S.ERROR, S.RED),
    "相符": (S.MINT, S.TEAL),
    "未核对": (S.MIST, S.MUTED),
    "待核": (S.WARN, S.AMBER),
    "试画": (S.MIST, S.MUTED),
}


def _table(book, name, title, subtitle, headers, widths, rows, *, flags=()):
    ws = book.create_sheet(name)
    S.table_header(ws, title, subtitle, headers, widths, freeze=2, count=len(rows))
    portrait = sum(widths) <= 125
    if portrait:
        ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT
    ws.sheet_properties.tabColor = S.TEAL
    for index, row in enumerate(rows, 5):
        height = 23
        for col, (val, w) in enumerate(zip(row, widths, strict=True), 1):
            bg = S.PAPER if index % 2 else S.MIST
            color = S.TEXT
            if col in flags:
                bg, color = STATES.get(val, (bg, color))
            numeric = isinstance(val, (int, float))
            center = not numeric and w <= 16
            S.put(
                ws,
                index,
                col,
                val,
                bg=bg,
                color=color,
                bold=col in flags,
                wrap=not numeric,
                indent=0 if center or (numeric and w < 15) else 1,
                align="right" if numeric else "center" if center else "left",
                bottom=S.RULE,
                fmt=S.numeric_format(val),
            )
            if isinstance(val, str):
                height = max(height, S.height_for(val, w - 3))
        ws.row_dimensions[index].height = height
    # 末页只有几行时按 A4 可印区域微调缩放。长表按宽度正常分页，避免字号过小。
    if len(rows) <= 120:
        usable = (560, 775) if portrait else (800, 525)
        scale = min(1, usable[0] / (sum(widths) * 5.55))
        head = sum(ws.row_dimensions[i].height for i in range(1, 5))
        body = sum(ws.row_dimensions[i].height for i in range(5, len(rows) + 5))
        pages = ceil(body / (usable[1] / (scale * 0.93) - head))
        if 1 <= pages <= 4:
            ws.page_setup.fitToHeight = pages
    return ws


def _mark(book, path):
    book.properties.creator = "图纸出表"
    book.properties.lastModifiedBy = "图纸出表"
    book.save(path)
    check = load_workbook(path, read_only=True, data_only=False)
    try:
        if check.sheetnames != book.sheetnames:
            raise ValueError("工作簿缺少核验信息。")
        for sheet in check.worksheets:
            if any(c.data_type in ("f", "e") for row in sheet for c in row):
                raise ValueError("核验表中发现异常公式或错误值。")
    finally:
        check.close()


def _book():
    book = Workbook()
    book.remove(book.active)
    return book


@dataclass
class Report:
    audit: Audit
    plan: Plan | None = None
    review: Review | None = None
    sample: bool = False
    reviewer: str = ""

    def __post_init__(self):
        if self.review and self.review.audit_id != audit_id(self.audit):
            raise ValueError("AI 复核与本次文件指纹不符。")

    @property
    def notes(self):
        return self.review.by_code() if self.review else {}

    @property
    def subject(self):
        if not self.plan:
            return "独立文件核验"
        p = self.plan.project
        return "    ".join(t for t in (p.get("company"), p["title"], p.get("customer"), p["revision"]) if t)

    @property
    def prefix(self):
        return "试画    /    " if self.sample else ""

    def source(self, book, reading: Reading, *, dwg):
        title = "DWG 实测" if dwg else "DXF 算法"
        head = [
            "部件编号",
            "部件名称",
            "长(mm)",
            "宽(mm)",
            "厚(mm)",
            "数量",
            "墙号",
            "构件",
            "材质饰面",
            "纹理",
            "实体句柄",
        ]
        widths = [14, 17, 13, 13, 12, 10, 12, 13, 23, 12, 25]
        units = {p.code: p for p in self.plan.pieces} if self.plan else {}
        notes = self.notes
        if dwg:
            head += ["AI 意见"]
            widths += [12]
        head.append("计价复核")
        widths.append(13)
        oversized = self.plan.over_stock() if self.plan else set()
        incomplete = not self.audit.matches or self.audit.views is None
        rows = []
        for m in reading.parts:
            ref = units.get(m.code)
            spec = (ref.wall, ref.owner, ref.material, ref.grain) if ref else ("", "", "", "")
            handles = "、".join(m.handles[:9]) + (" 等" if len(m.handles) > 9 else "")
            row = [m.code, m.name, *m.size, m.quantity, *spec, handles]
            if dwg:
                row.append(notes[m.code].conclusion if m.code in notes else "未复核")
            pending = (
                incomplete or m.code in oversized or (m.code in notes and notes[m.code].conclusion != "一致")
            )
            row.append("试画" if self.sample else "待核" if pending else "")
            rows.append(row)
        count = sum(m.quantity for m in reading.parts)
        info = (
            "按板件轮廓、厚度与身份标记分组。每件句柄见实测索引。" if dwg else "从 AX-PART 图层读取下料公式。"
        )
        if self.plan:
            info += "墙号、构件与饰面来自需求书。"
        if reading.errors:
            info += f"有 {len(reading.errors)} 处异常，请先看核验提示。"
        _table(
            book,
            title,
            self.prefix + title + f"下料表    /    {count} 件",
            self.subject + "\n" + info,
            head,
            widths,
            rows,
            flags=(12, 13) if dwg else (12,),
        )
        if reading.model and reading.model.solids:
            self.assembly(book, reading, dwg)
        if dwg:
            corners = {f.handle: f for f in reading.contours}

            def index_row(m, h):
                f = corners.get(h)
                if not f:
                    return (m.code, m.name, h, *m.size, "", "", "", "", "")
                x, y = zip(*f.corners)
                return (m.code, m.name, h, *m.size, f.text_handle, min(x), min(y), max(x), max(y))

            _table(
                book,
                "实测索引",
                "板件实体索引",
                "各实体按句柄定位。长宽取自板件的 X、Y 方向，厚度取自挤出厚度。",
                (
                    "板号",
                    "名称",
                    "轮廓句柄",
                    "长度 mm",
                    "宽度 mm",
                    "厚度 mm",
                    "标记句柄",
                    "最小 X",
                    "最小 Y",
                    "最大 X",
                    "最大 Y",
                ),
                (13, 18, 14, 13, 13, 13, 14, 16, 16, 16, 16),
                [index_row(m, h) for m in reading.parts for h in m.handles],
            )
            if self.review:
                self.opinions(book)
        if reading.errors:
            self.alerts(book, reading.errors, with_plan=False)

    def assembly(self, book, reading, dwg):
        from drawing.cabinet.model import ROLES

        title = ("DWG" if dwg else "DXF") + " 三维"
        rows = []
        for p in reading.model.solids:
            anchor = {"left": "左", "right": "右"}.get(p.hinge, "")
            rows.append((p.code, p.cabinet, ROLES[p.role], p.handle, *p.center, *p.size, anchor))
        _table(
            book,
            title,
            title + "装配实体    /    " + str(len(rows)) + " 件",
            "直接读取 ACIS 实体。中心为图中装配区的世界坐标，尺寸为三轴跨度，单位 mm。与墙面安装坐标分开记录。",
            (
                "板号",
                "柜号",
                "用途",
                "实体句柄",
                "中心 X",
                "中心 Y",
                "中心 Z",
                "X 跨度",
                "Y 跨度",
                "Z 跨度",
                "铰链侧",
            ),
            (13, 13, 14, 15, 17, 17, 17, 14, 14, 14, 11),
            rows,
        )

    def alerts(self, book, errors, *, with_plan=True):
        rows = [("异常", "图纸测量", s) for s in errors]
        if with_plan and self.plan:
            rows.extend((s.level, s.field, s.message) for s in self.plan.brief.issues)
        if rows:
            _table(
                book,
                "核验提示",
                "需人工处理的项目",
                "图纸错误可阻止核验。原板、开启方向和工艺提示仍需人工复核。",
                ("状态", "定位", "具体说明"),
                (16, 24, 84),
                rows,
                flags=(1,),
            )

    def opinions(self, book):
        rows = list(self.review.lines(self.audit))
        _table(
            book,
            "AI 复核",
            "AI 逐项复核意见",
            "模型    "
            + self.review.model
            + "\n只比较结论是否相符，模型给出的理由可能有误。请对照实测依据核查。",
            ("板号", "程序结果", "AI 意见", "模型原话 · 请核对", "程序实测依据    DXF → DWG", "结论对照"),
            (12, 13, 13, 62, 54, 15),
            rows,
            flags=(2, 3, 6),
        )

    def views(self, book):
        detail = self.audit.views
        if not detail:
            return

        def point(pt):
            return " / ".join(fmt(v) for v in pt)

        rows = [
            (
                "差异" if r.reason else "一致",
                r.handle,
                r.layer,
                r.reason or "标注实测一致",
                r.left,
                r.right,
                point(r.dxf_point),
                point(r.dwg_point),
            )
            for r in detail.changes + detail.same_dimensions
        ]
        _table(
            book,
            "图面核对",
            f"视图与标注    /    {len(detail.changes)} 处变化",
            f"DXF {detail.left_count} 个视图对象，DWG {detail.right_count} 个。按句柄比对视图图层，列出全部异常和尺寸标注。\n"
            "代表点为标注起点、矩形首点或文字锚点。数值列只填标注的几何测量值，单位 mm。",
            ("状态", "句柄", "图层", "检查结果", "DXF 值", "DWG 值", "DXF 代表点 X / Y", "DWG 代表点 X / Y"),
            (12, 13, 17, 34, 15, 15, 28, 28),
            rows,
            flags=(1,),
        )

    def summary(self, book):
        a = self.audit
        counts = a.summary()
        cover = book.create_sheet("核验概览")
        S.widths(cover, [19] * 6)
        cover.sheet_properties.tabColor = S.INK

        def wide(r, label, desc, warning=False):
            bg, color = (S.WARN, S.AMBER) if warning else (S.MINT, S.TEAL)
            S.span(cover, r, 1, 1, label, bg=bg, color=color, bold=True, align="center", wrap=True)
            S.span(cover, r, 2, 6, desc, bg=S.MIST, color=S.TEXT, indent=1, wrap=True, bottom=S.PAPER)
            cover.row_dimensions[r].height = S.height_for(desc, 85, minimum=32)

        S.span(
            cover,
            1,
            1,
            6,
            self.prefix + "板件交叉核验",
            bg=S.INK,
            color=S.PAPER,
            bold=True,
            size=18,
            indent=1,
        )
        cover.row_dimensions[1].height = 45
        wide(2, "项目", self.subject)
        wide(
            3,
            "校样状态",
            "仅供试画，等待使用者确认。"
            if self.sample
            else "试画确认人    " + self.reviewer
            if self.reviewer
            else "独立复核，未读取试画确认。",
        )
        labels = [
            ("DXF 公式", counts["DXF件数"], "件"),
            ("DWG 实测", counts["DWG件数"], "件"),
            ("板件差异", counts["差异"], "条"),
        ]
        cover.row_dimensions[4].height = 10
        for i, (key, value, unit) in enumerate(labels):
            first = i * 2 + 1
            bg, color = (
                (S.ERROR, S.RED) if i == 2 and value else (S.MINT, S.TEAL) if i == 1 else (S.MIST, S.INK)
            )
            for r, s, size in [(5, key, 10), (6, f"{value:,} {unit}", 16)]:
                S.span(
                    cover, r, first, first + 1, s, bg=bg, color=color, bold=True, align="center", size=size
                )
                cover.row_dimensions[r].height = 22 if r == 5 else 34
        cover.row_dimensions[7].height = 10
        wide(
            8,
            "核验结论",
            f"一致 {counts['一致']} 条，差异 {len(a.differences)} 条，无法核验 {len(a.errors)} 处。"
            + (f"图面差异 {len(a.views.changes)} 处。" if a.views else "")
            + ("两路数据一致。" if a.matches else "请先核查图纸与实测异常。"),
            not a.matches,
        )
        wide(
            9,
            "核验口径",
            f"同号匹配名称、长宽方向、厚度与数量。长宽厚各允许 {TOLERANCE:g} mm 误差，同号多规格需逐一核对。",
        )
        if self.review:
            stats = self.review.summary(a)
            flagged = stats["AI待核"]
            conflicts = stats["结论冲突"]
            wide(
                10,
                "AI 复核",
                f"{self.review.model}    已返回 {len(self.review.notes)} 条意见，{flagged} 条建议另行核查。AI 与程序判定冲突 {conflicts} 条。",
                bool(flagged or conflicts),
            )
        else:
            wide(10, "AI 复核", "尚未收到 AI 意见。可通过 MCP 或成品页重新测量后提交逐项复核。", True)
        wide(
            11,
            "查看图面核对" if a.views else "复核范围",
            f"柜体实体 {counts['DXF柜体实体'] or 0} / {counts['DWG柜体实体'] or 0} 件。"
            + (
                f"视图对象 {a.views.left_count} / {a.views.right_count} 个，尺寸标注 {a.views.dim_count} 个。"
                if a.views
                else "未核图面。"
            )
            + "请另核五金、承载、复尺与加工余量。",
            bool(a.views and a.views.changes),
        )
        if a.views:
            S.link(cover["A11"], "图面核对", "A1")
        wide(12, "DXF 指纹", a.dxf_id)
        wide(13, "DWG 指纹", a.dwg_id)
        if self.plan:
            wide(14, "需求书指纹", self.plan.brief.digest)
        issues = self.plan.brief.issues if self.plan else ()
        topics = []
        if a.errors:
            topics.append(f"无法核验 {len(a.errors)} 处")
        if a.differences:
            topics.append("差异 " + "、".join(i.code for i in a.differences[:3]))
        if a.views and a.views.changes:
            first = a.views.changes[0]
            topics.append(f"{first.layer} {first.handle}  {first.reason}")
        if issues:
            first = next((i for i in issues if i.field.startswith("G")), issues[0])
            topics.append(f"工艺与复尺提示 {len(issues)} 条。{first.message[:95]}")
        if self.review:
            verdicts = self.notes
            disputed = [r.code for r in a.items if verdicts[r.code].conclusion != "一致" or r.fields]
            if disputed:
                topics.append("核对 AI 意见 " + "、".join(disputed[:3]))
        wide(
            15,
            "请先处理" if topics else "下一步",
            "    ".join(topics) if topics else "请结合现场复尺、设计要求与加工条件复核。",
            bool(topics),
        )
        for col, name in ((1, "逐项核对"), (3, "DXF 算法"), (5, "DWG 实测")):
            cell = S.span(cover, 16, col, col + 1, "打开" + name, bg=S.MINT, align="center")
            S.link(cell, name, "A1")
        cover.row_dimensions[16].height = 34
        links = ["核验提示" if issues or a.errors else "", "实测索引", "AI 复核" if self.review else ""]
        for col, name in zip((1, 3, 5), links):
            if name:
                cell = S.span(cover, 17, col, col + 1, "打开" + name, bg=S.MIST, align="center")
                S.link(cell, name, "A1")
        cover.row_dimensions[17].height = 30
        S.setup(cover, "A1:F17", landscape=True, one_page=True)

    def comparison(self, book):
        def spec(m):
            if not m:
                return "缺失或不唯一"
            return m.name + "\n" + " × ".join(map(fmt, m.size)) + f"   /   {m.quantity} 件"

        rows = []
        notes = self.notes
        for r in sorted(self.audit.items, key=lambda i: (not i.fields, i.code)):
            delta = ""
            if r.fields and r.left and r.right:
                delta = "  ".join(
                    f"{k} {a - b:+.3f}"
                    for k, a, b in zip(("长", "宽", "厚"), r.right.size, r.left.size)
                    if abs(a - b) > TOLERANCE + 1e-8
                )
                if r.right.quantity != r.left.quantity:
                    delta += f" 件数 {r.right.quantity - r.left.quantity:+d}"
            rows.append(
                (
                    r.code,
                    "差异" if r.fields else "一致",
                    "、".join(r.fields),
                    spec(r.left),
                    spec(r.right),
                    delta.strip(),
                    notes[r.code].conclusion if r.code in notes else "未复核",
                )
            )
        _table(
            book,
            "逐项核对",
            "DXF 下料公式与 DWG 板件实测",
            "差异优先。尺寸为长 × 宽 × 厚，单位 mm。差值按 DWG 实测减 DXF 公式计算。",
            ("板号", "结论", "差异项", "DXF 标注", "DWG 实测", "差值", "AI 意见"),
            (14, 13, 22, 36, 36, 21, 14),
            rows,
            flags=(2, 7),
        )
        self.alerts(book, self.audit.errors)
        self.views(book)
        if self.plan:
            rows = [
                (
                    u.wall,
                    u.key,
                    item.code,
                    item.kind,
                    item.box.x,
                    item.box.z,
                    item.box.w,
                    item.box.h,
                    item.depth,
                )
                for u in self.plan.units
                for item in u.positions
            ]
            from drawing.cabinet.model import ROLES

            names = {**ROLES, "cladding": "护墙板", "jamb": "门套立板", "header": "门套横板"}
            _table(
                book,
                "板件定位",
                "板件安装位置",
                "按需求生成。X、Z 为立面左下角，正视宽高与下料方向可能不同，单位 mm。",
                ("墙号", "构件", "板号", "用途", "左距 X", "底高 Z", "正视宽", "正视高", "进深"),
                (14, 14, 12, 16, 16, 16, 16, 16, 15),
                [(w, u, c, names.get(k, k), *(round(v, 3) for v in dims)) for w, u, c, k, *dims in rows],
            )

    def save(self, folder: Path, *, review_only=False):
        outputs = []
        if not review_only:
            book = _book()
            self.source(book, self.audit.formulas, dwg=False)
            outputs.append(publish_copy(folder / "01_DXF算法下料表.xlsx", lambda path: _mark(book, path)))
        book = _book()
        self.source(book, self.audit.measurements, dwg=True)
        suffix = "与AI复核" if self.review else ""
        outputs.append(publish_copy(folder / f"02_DWG实测{suffix}.xlsx", lambda path: _mark(book, path)))
        book = _book()
        self.summary(book)
        self.comparison(book)
        self.source(book, replace(self.audit.formulas, errors=[]), dwg=False)
        self.source(book, replace(self.audit.measurements, errors=[]), dwg=True)
        outputs.append(publish_copy(folder / f"03_交叉核验{suffix}.xlsx", lambda path: _mark(book, path)))
        return outputs


def dxf_sample(path, plan, read):
    book = _book()
    report = Report(Audit(read, Reading(), []), plan, sample=True)
    report.source(book, read, dwg=False)
    return publish_copy(path, lambda dest: _mark(book, dest))
