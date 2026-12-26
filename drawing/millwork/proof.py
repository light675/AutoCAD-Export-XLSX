# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""供人审阅的矢量校样。校样码只出现在试画末页，不进入 MCP 返回值。"""

from __future__ import annotations

from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from drawing.files import publish_copy
from drawing.offers.pdf import _FONT_LOCK, BOLD, REGULAR, _fonts, _wrap

from .plan import Plan, fmt
from .views import PENS, details, locate, overview

W, H = landscape(A4)
LEFT, RIGHT = 32, W - 32
INK = "#152E42"
TEAL = "#08665F"
GRAY = "#506677"
LINE = "#CEDBDF"
MIST = "#F2F6F8"
PALE = "#EAF6F1"
NOTE = "#935426"
WHITE = "#FFFFFF"


class Proof:
    def __init__(self, plan, path, code):
        self.plan = plan
        self.code = code
        self.page = 0
        self.c = Canvas(str(path), pagesize=(W, H), pageCompression=1)
        self.c.setAuthor("图纸出表")
        self.c.setTitle("局部试画校样" if code else "全屋木作校对图")

    def text(self, x, y, s, size=9, color=INK, *, bold=False, width=0, align="left"):
        font = BOLD if bold else REGULAR
        s = str(s)
        if width and stringWidth(s, font, size) > width:
            length = stringWidth(s, font, size)
            size = max(min(7.5, size), size * width / length)
            if stringWidth(s, font, size) > width:
                s = _wrap(s, max(2, width - 1.2 * size), font, size)[0] + "…"
        self.c.setFont(font, size)
        self.c.setFillColor(HexColor(color))
        {"center": self.c.drawCentredString, "right": self.c.drawRightString, "left": self.c.drawString}[
            align
        ](x, y, s)

    def rect(self, x, y, w, h, fill, border=None, weight=0.65):
        c = self.c
        c.setFillColor(HexColor(fill))
        if border:
            c.setStrokeColor(HexColor(border))
            c.setLineWidth(weight)
        c.rect(x, y, w, h, fill=1, stroke=bool(border))

    def line(self, x, y, a, b, color=LINE, weight=0.55):
        self.c.setStrokeColor(HexColor(color))
        self.c.setLineWidth(weight)
        self.c.line(x, y, a, b)

    def head(self, title, subtitle, category):
        self.page += 1
        p = self.plan.project
        self.text(LEFT, H - 32, "全屋木作    /    " + category, 10, TEAL, bold=True)
        self.text(
            RIGHT,
            H - 32,
            f"{p['title']}     {p['revision']}      {p['measurement']}尺寸",
            9,
            GRAY,
            width=400,
            align="right",
        )
        self.line(LEFT, H - 44, RIGHT, H - 44, TEAL, 1.4)
        self.text(LEFT, H - 77, title, 21, bold=True, width=610)
        self.text(LEFT, H - 97, subtitle, 10, GRAY, width=730)
        self.text(
            RIGHT,
            H - 75,
            "局部试画" if self.code else "方案校对",
            14,
            NOTE if self.code else TEAL,
            align="right",
            bold=True,
        )
        self.text(RIGHT, H - 97, "单位  mm", 9, GRAY, align="right")
        self.line(LEFT, 48, RIGHT, 48)
        self.text(LEFT, 28, "图纸出表    /    " + self.plan.brief.digest[:12], 8.5, GRAY)
        self.text(
            W / 2,
            28,
            "按标注复核，勿直接量图下料。现场尺寸、连接工艺和五金仍需确认。",
            8.5,
            GRAY,
            align="center",
        )
        self.text(RIGHT, 28, f"{self.page:02}", 10, TEAL, bold=True, align="right")

    def drawing(self, v, x0, y0, width, height, *, maximum=None):
        """在分配区域等比绘制，文字保持纸面字号。小于可印范围的标识留给 DXF。"""
        scale = min((width - 43) / v.w, (height - 52) / v.h)
        if maximum is not None:
            scale = min(scale, maximum)
        w, h = v.w * scale, v.h * scale
        x = x0 + (width - w) / 2 + 10
        y = y0 + (height - h) / 2
        self.text(x + w / 2, y + h + 12, v.title, 9.2, GRAY, bold=True, align="center", width=width - 5)
        self.rect(x, y, w, h, "#FCFDFE", INK, 0.9)
        for mark in v.marks:
            b = mark.box
            _, edge, fill = PENS[mark.pen]
            self.rect(
                x + b.x * scale, y + b.z * scale, b.w * scale, b.h * scale, "#" + fill, "#" + edge, 0.65
            )
            if mark.hinge:
                self.c.setDash(3, 2)
            for p, q in v.edges(mark):
                self.line(
                    x + p[0] * scale,
                    y + p[1] * scale,
                    x + q[0] * scale,
                    y + q[1] * scale,
                    "#" + (PENS["HINGE"][1] if mark.hinge else edge),
                    0.55,
                )
            self.c.setDash()
            if mark.text and b.w * scale > 27 and b.h * scale > 13:
                cx, cy = b.center
                self.text(
                    x + cx * scale,
                    y + cy * scale - 2.8,
                    mark.text,
                    7.3,
                    "#" + edge,
                    align="center",
                    width=b.w * scale - 4,
                )
        for u in (x, x + w):
            self.line(u, y - 3, u, y - 16, GRAY)
            self.line(u - 2, y - 14, u + 2, y - 10, GRAY, 0.75)
        self.line(x - 2, y - 12, x + w + 2, y - 12, GRAY)
        self.text(x + w / 2, y - 23, fmt(v.w), 8, GRAY, align="center")
        for u in (y, y + h):
            self.line(x - 3, u, x - 16, u, GRAY)
            self.line(x - 14, u - 2, x - 10, u + 2, GRAY, 0.75)
        self.line(x - 12, y - 2, x - 12, y + h + 2, GRAY)
        self.c.saveState()
        self.c.translate(x - 18, y + h / 2)
        self.c.rotate(90)
        self.text(0, 0, fmt(v.h), 8, GRAY, align="center")
        self.c.restoreState()

    def spread(self, views):
        # 俯视剖面单独放在下方，与立面和侧剖面保持清楚的间隔。
        front = views[:-1] if len(views) > 1 else views
        bottom = 116
        if len(views) > 1:
            self.drawing(views[-1], LEFT, bottom, 495, 131)
            bottom += 142
        total = sum(v.w for v in front)
        cursor = LEFT
        scale = min((495 - 48 * len(front)) / total, (480 - bottom - 52) / max(v.h for v in front))
        for v in front:
            w = 48 + (495 - 48 * len(front)) * v.w / total
            self.drawing(v, cursor, bottom, w, 480 - bottom, maximum=scale)
            cursor += w

    def table(self, caption, labels, rows, info):
        x = 550
        self.text(x, 459, caption, 12, TEAL, bold=True)
        self.rect(x, 420, RIGHT - x, 25, INK)
        stops = [x + 9, x + 56, x + 107, RIGHT - 9]
        widths = [43, 48, 109, 26]

        def line(row, y, color, bold=False):
            for i, v in enumerate(row):
                self.text(
                    stops[i],
                    y,
                    v,
                    8.3,
                    color,
                    width=widths[i],
                    bold=bold,
                    align="right" if i == 3 else "left",
                )

        line(labels, 429, WHITE, True)
        for i, row in enumerate(rows):
            top = 420 - i * 22
            if i % 2 == 0:
                self.rect(x, top - 22, RIGHT - x, 22, MIST)
            line(row, top - 14, INK)
        y = 420 - len(rows) * 22
        self.line(x, y, RIGHT, y)
        for desc in info:
            for t in _wrap(desc, RIGHT - x, REGULAR, 8.7):
                if y < 143:
                    return
                y -= 15
                self.text(x, y, t, 8.7, GRAY)

    def foot(self, content, final):
        if self.code and final:
            self.rect(LEFT, 63, RIGHT - LEFT, 38, PALE)
            self.text(LEFT + 12, 78, "确认码   " + self.code, 13, TEAL, bold=True)
            self.text(
                LEFT + 205,
                78,
                "请核对位置、尺寸、分格、材料和接法。认可本次试画后，再输入确认码生成整套图。",
                9.3,
                TEAL,
                width=RIGHT - LEFT - 220,
            )
        else:
            self.rect(LEFT, 63, RIGHT - LEFT, 38, MIST)
            self.text(LEFT + 12, 78, content, 9.3, GRAY, width=RIGHT - LEFT - 22)
        self.c.showPage()

    def wall(self, wall):
        v = overview(self.plan, wall)
        rows = []
        for u in self.plan.units:
            if u.wall == wall["id"]:
                rows.append(
                    (u.key, u.title.split()[-1], f"{fmt(u.box.w)} × {fmt(u.box.h)}", len(u.positions))
                )
        for r in self.plan.brief.data["obstacles"]:
            if r["wall"] == wall["id"]:
                rows.append((r["id"], r["name"], f"{fmt(r['width'])} × {fmt(r['height'])}", "避让"))
        if not rows:
            return
        for n in range(0, len(rows), 10):
            self.head(v.title, "面向墙面，以左下角为原点。横向向右为 X，高度向上为 Z。", "墙面总览")
            self.drawing(v, LEFT, 121, 488, 345)
            self.table(
                f"墙面构成    {n // 10 + 1} / {(len(rows) + 9) // 10}",
                ("编号", "类别", "外廓宽 × 高", "件数"),
                rows[n : n + 10],
                [
                    f"前方净空  {fmt(wall['clear_depth'])} mm",
                    "交叉框为避让区，虚线尖端为铰链侧。门套外廓含套线。",
                ],
            )
            self.foot("按各墙面分别定位。相邻墙转角、墙体偏斜、门扇扫掠范围及现场管线应另行复核。", False)

    def unit(self, u):
        items = [p for p in self.plan.pieces if p.owner == u.key]
        notes = [u.row["material"]]
        if u.section == "cabinets":
            notes.append(
                f"侧包顶底。板厚 {fmt(u.row['thickness'])}，背板 {fmt(u.row['back'])}，门缝 {fmt(u.row['gap'])}。"
            )
            if u.row["doors"]:
                notes.append("柜门折线尖端指向铰链侧，首扇铰链在" + u.row["hinge"] + "侧。")
        if u.section == "casings":
            r = u.row
            notes.append(
                f"筒子板厚 {fmt(r['lining'])}，墙厚 {fmt(r['depth'])}。套线宽 {fmt(r['trim'])}，安装缝 {fmt(r['gap'])}。"
            )
        if u.section == "cladding":
            notes.append("按矩形拆板，接缝位置由现场确认。")
        if u.row.get("notes"):
            notes.append(u.row["notes"])
        extra = [
            i.message for i in self.plan.brief.issues if i.field == u.key or i.message.startswith(u.key + " ")
        ]
        for n in range(0, len(items), 10):
            self.head(u.title, locate(u), "构件详图")
            self.spread(details(u))
            rows = [
                (p.code, p.measure.name, " × ".join(map(fmt, p.measure.size)), p.measure.quantity)
                for p in items[n : n + 10]
            ]
            self.table(
                f"板件明细    {n // 10 + 1} / {(len(items) + 9) // 10}",
                ("板号", "名称", "长 × 宽 × 厚", "件数"),
                rows,
                [*(extra if self.code else []), *notes],
            )
            self.foot(
                "    ".join(extra) or "尺寸均按成品标注，未扣除刀缝、封边余量或五金孔位。请结合核验表复查。",
                n + 10 >= len(items),
            )

    def save(self):
        if not self.code:
            for wall in self.plan.walls.values():
                self.wall(wall)
        for unit in self.plan.units:
            self.unit(unit)
        self.c.save()


def proof(plan: Plan, path: Path, *, code=""):
    plan.brief.require()
    if code and len(plan.units) != 1:
        raise ValueError("一次仅允许试画一个构件。")
    with _FONT_LOCK:
        _fonts()
        return publish_copy(path, lambda tmp: Proof(plan, tmp, code).save())
