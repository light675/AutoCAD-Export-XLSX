# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""试排图。预览与保存共用同一份矢量 PDF，页码与原板索引一致。"""

from __future__ import annotations

from io import BytesIO

from reportlab.pdfgen.canvas import Canvas

from drawing.offers.pdf import _FONT_LOCK, _fonts

from .plan import fmt
from .proof import GRAY, INK, LEFT, LINE, MIST, NOTE, PALE, RIGHT, TEAL, WHITE, H, Proof, W
from .stock import SCALE, Trial
from .stock_books import COVER_ROWS, batches, number, page_offset, size


class LayoutPDF(Proof):
    def __init__(self, trial, output):
        self.data = trial
        self.plan = trial.plan
        self.c = Canvas(output, pagesize=(W, H), pageCompression=1)
        self.c.setAuthor("图纸出表")
        self.c.setTitle("原板试排与待核用料")
        self.page = 0
        self.code = ""

    def header(self, title, subtitle, section):
        self.head(title, subtitle, section)
        tag = f"p{self.page}"
        self.c.bookmarkPage(tag)
        self.c.addOutlineEntry(title, tag)

    def rows(self, heads, widths, rows):
        for n, values in enumerate([heads, *rows]):
            y = 417 - 27 * n
            self.rect(LEFT, y, RIGHT - LEFT, 26, TEAL if not n else MIST if n % 2 else WHITE)
            x = LEFT
            for i, (value, width) in enumerate(zip(values, widths, strict=True)):
                col = WHITE if not n else NOTE if i == len(values) - 1 and value else INK
                self.text(x + 8, y + 9, value, 9, col, width=width - 16, bold=not n or i == 0)
                x += width

    def summary(self):
        t = self.data
        groups = list(batches(t))
        for start in range(0, len(groups), COVER_ROWS):
            self.header(
                f"试排 {len(t.sheets)} 张    /    排入 {t.placed} 件    待核 {len(t.held)} 件",
                t.caption + "    已用整板的面积占用率 " + f"{t.utilization:.1%}",
                "材料试算",
            )
            self.rect(LEFT, 452, RIGHT - LEFT, 30, PALE)
            self.text(LEFT + 10, 463, t.assumptions, 10, TEAL, bold=True)
            self.rows(
                ("材质", "厚度", "原板张数", "排入件数", "投影面积 ㎡", "占用率", "首张原板", "待核件数"),
                (180, 65, 85, 85, 110, 75, 85, 90),
                [
                    (m, fmt(d), n, q, f"{area:.4f}", used, first, count)
                    for m, d, n, q, area, used, count, first in groups[start : start + COVER_ROWS]
                ],
            )
            self.text(
                LEFT,
                91,
                "张数只含排入部分。排入件数加待核件数等于本次需求件数。未核板件详见待核页或工作簿。",
                10,
                INK,
            )
            self.text(
                LEFT,
                67,
                "按矩形直切试算。未处理对花、缺陷、压料、修边工序和封边增减量。请按车间条件复核，勿直接采购或开料。",
                9,
                NOTE,
            )
            self.c.showPage()

    def holds(self):
        t = self.data
        for start in range(0, len(t.held), COVER_ROWS):
            self.header("暂未排入    /    需核对 " + str(len(t.held)) + " 件", t.caption, "待核板件")
            self.text(LEFT, 465, "以下板件未进入试排张数。原设计、数量和报价均未改变。", 10, NOTE, bold=True)
            rows = []
            for h in t.held[start : start + COVER_ROWS]:
                p = h.blank.item
                rows.append(
                    (
                        h.blank.label,
                        f"{p.owner}  {p.measure.name}",
                        p.material,
                        " × ".join(map(fmt, p.measure.size)),
                        h.reason,
                    )
                )
            self.rows(
                ("板号-序号", "构件与名称", "材质", "长 × 宽 × 厚", "未排原因"),
                (99, 114, 116, 134, 312),
                rows,
            )
            self.text(LEFT, 75, "待核原因与每一件的完整规格可在工作簿「暂未排入」中查看。", 9, GRAY)
            self.c.showPage()

    def sheet(self, index, s):
        t = self.data
        self.header(f"{number(index)}     {s.batch[0]}    /    {fmt(s.batch[1])} mm", t.caption, "原板试排")
        self.rect(LEFT, 448, RIGHT - LEFT, 32, PALE)
        self.text(
            LEFT + 10,
            460,
            f"排入 {len(s.placements)} 件     /     占用率 {s.used / t.area:.1%}     /     最大矩形余料 {size(s.largest)} mm",
            10,
            TEAL,
            bold=True,
        )
        self.text(RIGHT - 10, 460, f"第 {index} / {len(t.sheets)} 张", 9, TEAL, align="right")
        width, height = t.size
        scale = min((RIGHT - LEFT - 28) / width, 327 / height)
        w, h = width * scale, height * scale
        x = LEFT + (RIGHT - LEFT - w) / 2
        y = 101 + (327 - h) / 2
        self.rect(x, y, w, h, "#F5EDD9", INK)
        net = t.net
        self.rect(x + net.x * scale, y + net.y * scale, net.w * scale, net.h * scale, MIST, LINE, 0.45)
        for p in s.placements:
            b = p.box
            ax, ay = x + b.x * scale, y + b.y * scale
            bw, bh = b.w * scale, b.h * scale
            tint, stroke = ("#DDEAF7", "#355C8A") if p.rotated else ("#C8E8DE", TEAL)
            self.rect(ax, ay, bw, bh, tint, stroke, 0.55)
            self.c.saveState()
            self.c.translate(ax + bw / 2, ay + bh / 2)
            if bh > bw:
                self.c.rotate(90)
                bw, bh = bh, bw
            if bw >= 39 and bh >= 11:
                title = p.blank.label + ("  转" if p.rotated and bw > 71 else "")
                self.text(
                    0,
                    2 if bh >= 29 else -2.4,
                    title,
                    9 if bw >= 59 else 7,
                    INK,
                    align="center",
                    bold=True,
                    width=bw - 4,
                )
                if bh >= 29 and bw >= 67:
                    self.text(0, -10, size(b), 8, GRAY, align="center", width=bw - 5)
            self.c.restoreState()
        self.text(x, y - 13, "0", 8, GRAY)
        self.text(x + w, y - 13, f"X   {fmt(width / SCALE)}", 8, GRAY, align="right")
        self.text(x, y + h + 6, f"Y   {fmt(height / SCALE)}", 8, GRAY)
        self.text(
            LEFT,
            66,
            "绿色为原向，蓝色为转 90°。尺寸按 X × Y 标示。窄件及详细坐标见「板件位置」。浅灰区域含锯缝和余料。",
            9,
            GRAY,
        )
        self.c.showPage()

    def draw(self):
        self.summary()
        self.holds()
        if self.page != page_offset(self.data):
            raise ValueError("试排图页码不一致。")
        for n, s in enumerate(self.data.sheets, 1):
            self.sheet(n, s)
        self.c.save()


def preview_layout(trial: Trial):
    trial.verify()
    stream = BytesIO()
    with _FONT_LOCK:
        _fonts()
        LayoutPDF(trial, stream).draw()
    return stream.getvalue()
