# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""生成纯虚构的练习图框、柜体立面和拆单文字。示意线不参与计量。"""


def _elevations(layout, x, y, variant):
    style = {"layer": "示意线"}
    x += 72
    y += 65

    def line(parts):
        layout.add_lwpolyline([(x + a, y + b) for a, b in parts], dxfattribs=style)

    def box(a, b, w, h):
        line([(a, b), (a + w, b), (a + w, b + h), (a, b + h), (a, b)])

    # 正面和侧面。七个小图框分别用于练习常见的复核情形。
    box(0, 0, 540, 240)
    box(6, 6, 528, 228)
    box(267, 6, 6, 228)
    box(677, 0, 123, 240)
    box(683, 6, 111, 228)
    line([(-22, -5), (562, -5)])
    line([(650, -5), (825, -5)])
    if variant == 1:
        box(-5, 240, 550, 15)
        box(670, 240, 137, 15)
    for h in (66, 126, 186) if variant in (2, 3) else (121,):
        box(6, h, 261, 5)
        box(273, h, 261, 5)
        box(683, h, 111, 5)
    if variant in (0, 4):
        for start, stop in ((9, 264), (531, 276)):
            line([(stop, 9), (start, 120), (stop, 231)])
            for a in range(2):
                layout.add_circle((x + start, y + 40 + a * 160), 4, dxfattribs=style)
    if variant == 6:
        line([(6, 6), (534, 234)])
        line([(6, 234), (534, 6)])
    # 无数值的尺寸界线。所有数字只来自上方文字，便于逐行追溯。
    for a in (0, 540, 677, 800):
        line([(a, -13), (a, -43)])
        line([(a - 6, -39), (a + 6, -27)])
    line([(-9, -33), (549, -33)])
    line([(668, -33), (809, -33)])


def sample_drawing(path):
    """示例只含虚构的板件和图框。生成的 DXF 与用户图纸走相同的完整流程。"""
    import ezdxf

    doc = ezdxf.new("R2010", units=4)
    layout = doc.modelspace()
    doc.layers.add("图框", color=3)
    doc.layers.add("示意线", color=8)
    for i, body in enumerate(
        [
            r"B01 电视柜\P侧板 800×400×18=2 两面封边\P底板 1.8m×40cm×18mm=1",
            r"D02 收边条 1800*55*18=3",
            r"B03 层板 860×350×18=2",
            r"B03 层板 880×350×18=2",
            r"HB05 门板 800×420×18=两扇 现场复尺",
            r"T08 顶板 1800×410×18",
            r"背板 1760×760×9=1",
        ]
    ):
        x = (i % 3) * 1300
        y = -(i // 3) * 900
        layout.add_lwpolyline(
            [(x, y), (x + 1000, y), (x + 1000, y + 600), (x, y + 600)],
            close=True,
            dxfattribs={"layer": "图框"},
        )
        _elevations(layout, x, y, i)
        layout.add_text("下单日期 2026-06-18", dxfattribs={"insert": (x + 50, y + 640), "height": 16})
        layout.add_mtext(body, dxfattribs={"insert": (x + 60, y + 450), "char_height": 18})
    layout.add_text("备用条 450×30×12=2", dxfattribs={"insert": (-500, 100), "height": 12})
    doc.saveas(path)
