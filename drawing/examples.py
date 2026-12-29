# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""仅创建虚构的练习文件。与实际导入走相同入口，不依赖仓库内的示例数据。"""

from __future__ import annotations

import csv
import tempfile
from dataclasses import replace
from pathlib import Path

from desktop_models import DEMO_NAME
from drawing.files import unused

from .cabinet.layout import Design, build
from .cabinet.model import Assembly

IMAGE = "玄关柜 · 扫描表.png"
PDF = "玄关柜 · 双页方向练习.pdf"
NORMAL = "双列柜 · 坐标模板.csv"
ERRORS = "双列柜 · 错位检查.json"
SOLIDS = "双列柜 · 三维实体.dxf"
TRIAL = "书柜 · 切料试拼.csv"
TARGET = "待补名称.xlsx"
REFERENCE = "已核参考表.csv"
OLD = "餐边柜 · 初稿.csv"
NEW = "餐边柜 · 复尺后.csv"
CATALOG_OLD = "书房 · 目录初稿.dxf"
CATALOG_NEW = "书房 · 目录复核.dxf"
WOOD = "梧桐里 · 全屋木作需求.docx"
NOTES = "玄关 · 沟通记录.txt"
CORRECTION = "书柜 · 校订练习.dxf"

GUIDE = """图纸出表  |  离线练习文件

本目录均为软件生成的虚构样例。请勿用作实际报价或生产依据。

1. 导出工作台
   导入「样例 · 客厅柜.dxf」。检查同编号不同尺寸、漏写数量和复尺提示。
   导入「玄关柜 · 扫描表.png」。4 行表格和表外 1 行标注需要逐项核对。
   「玄关柜 · 双页方向练习.pdf」是同一页的两个方向，用于测试旋转，不能合计下料。
   若设置过起止页或固定角度，请先恢复从第 1 页开始和自动方向。

2. 三维柜体
   导入「双列柜 · 坐标模板.csv」，查看 16 块板的位置、接触和铰链方向。
   导入「双列柜 · 错位检查.json」，对照两处故意改动的层板，查看干涉和开门轨迹。
   「双列柜 · 三维实体.dxf」是同一错位样例的三维实体，未提供铰链方向和柜体边界。
   该图可直接拖入工作台，或在三维柜体中单独打开。
   工作台导入「书柜 · 切料试拼.csv」，在核查结果点击三维核查。比较两组顶板长度和假设接法。

3. 智能补名
   选择「待补名称.xlsx」和「已核参考表.csv」。核对原文、同号同规格和冲突项。
   勾选要采用的名称或手工填写，另存为新副本。对比原表中的前两列、备注和公式。

4. 版本对照
   依次选择「餐边柜 · 初稿.csv」与「餐边柜 · 复尺后.csv」。核实层板尺寸和件数、门板工艺及单价，
   检查新增与减少的板件，导出含差异和原始位置的复核清单。
   勾选「只比目录」后点「试用样例」，对照虚构书房的图名、材料规格和设备标注。

5. 全屋出图
   在「全屋出图」导入「梧桐里 · 全屋木作需求.docx」，查看护墙板、门套和柜体。
   检查提示，特别是超出原板尺寸的 G0009。选 C01 试画，打开 PDF 逐项核对，再由本人确认。
   完整出图依赖本机 AutoCAD Core Console。成品包括 DXF、DWG、PDF、三维模型与三份工作簿。
   也可以在「对话整理」粘贴「玄关 · 沟通记录.txt」，选择离线提取，检查 60 个字段。

6. DXF 校订
   在「DXF 校订」拖入「书柜 · 校订练习.dxf」，对照原文与修改预览。
   只勾选确认的建议，另存 DXF 副本。核对原件未改动，检查校订清单和核验记录。
"""


def cabinet_example(*, faulty: bool) -> Assembly:
    model = build(Design(width=1600, height=2150, dividers=1, doors=4), source="双列柜示例")
    if faulty:
        model.panels[5] = replace(model.panels[5], center=(400, 280, 540))
        model.panels[7] = replace(model.panels[7], size=(790, 531, 18))
        model.notes.append("虚构示例。P006 向前错位，P008 尺寸偏大。")
    return model


def _trial(path):
    """A 组同宽顶底，B 组故意让顶板多出 24 mm。"""
    rows = [
        ("左右侧板", 1800, 480, 18, 2),
        ("顶板", 764, 480, 18, 1),
        ("底板", 764, 480, 18, 1),
        ("活动层板", 764, 455, 18, 3),
        ("背板", 800, 1800, 9, 1),
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("柜号", "部件编号", "部件名称", "长(mm)", "宽(mm)", "厚(mm)", "数量"))
        for group in ("A", "B"):
            for name, a, b, t, n in rows:
                length = a + 24 if group == "B" and name == "顶板" else a
                writer.writerow(("书柜 " + group, group + "01", name, length, b, t, n))


def _solids(path: Path, model: Assembly):
    import ezdxf

    from drawing.cabinet.acis_writer import write_box

    doc = ezdxf.new("R2018", units=4)
    for i, part in enumerate(model.panels):
        layer = f"{part.code} {part.name}"
        doc.layers.add(layer, color=(i % 6) + 1)
        entity = doc.modelspace().add_3dsolid(dxfattribs={"layer": layer})
        write_box(entity, part.center, part.size)
    doc.saveas(path)


def _names(root: Path):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    ws = book.active
    ws.title = "板件明细"
    ws.append(["编号", "材质", "部件名称", "长", "宽", "厚", "数量", "原始行", "备注", "投影面积 m²"])
    for row, values in enumerate(
        [
            ("G01", "多层板", "", 1800, 400, 18, 1, "左侧板 1800×400×18=1", "两面封边"),
            ("G02", "多层板", "", 1800, 400, 18, 1, "", "右侧板"),
            ("G03", "多层板", "", 764, 360, 18, 3, "", "活动层板倒角"),
            ("G04", "纤维板", "背板", 1800, 800, 9, 1, "", "保留已有名称"),
            ("G05", "多层板", "", 764, 400, 18, 1, "", "双面喷漆"),
            ("G06", "多层板", "", 764, 400, 18, 1, "", "需确认方向"),
            ("G07", "多层板", "", 784, 410, 18, 1, "", "加厚"),
            ("G08", "多层板", "", 784, 30, 18, 1, "", "踢脚线"),
        ],
        2,
    ):
        ws.append([*values, f"=D{row}*E{row}*G{row}/1000000"])
        if not values[2]:
            ws.cell(row, 3).fill = PatternFill("solid", fgColor="FFF2CE")
        ws.cell(row, 10).number_format = "0.000"
        ws.row_dimensions[row].height = 24
    for col, width in enumerate((11, 14, 19, 11, 11, 10, 9, 33, 22, 18), 1):
        ws.column_dimensions[get_column_letter(col)].width = width
        cell = ws.cell(1, col)
        cell.fill = PatternFill("solid", fgColor="135B53")
        cell.font = Font(name="微软雅黑", bold=True, color="FFFFFF")
    ws.row_dimensions[1].height = 27
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = ws.dimensions
    book.save(root / TARGET)
    book.close()
    with (root / REFERENCE).open("w", newline="", encoding="utf-8-sig") as file:
        csv.writer(file).writerows(
            [
                ("编号", "部件名称", "长", "宽", "厚", "数量"),
                ("G05", "底板", 764, 400, 18, 1),
                ("G07", "上盖板", 784, 410, 18, 1),
                ("G09", "顶板", 764, 400, 18, 1),
            ]
        )


def _revisions(root):
    same = [("G01", "左侧板", 880, 410, 18, 1, 110, "双面"), ("G01", "右侧板", 880, 410, 18, 1, 110, "双面")]
    old = [
        *same,
        ("G01", "活动层板", 764, 385, 18, 2, 110, "前口封边"),
        ("G01", "门板", 840, 394, 18, 2, 158, "铣拉手"),
        ("G02", "踢脚板", 800, 75, 18, 1, 100, ""),
    ]
    new = [
        ("G03", "封板", 880, 55, 18, 1, 132, "右侧收口"),
        ("G01", "门板", 840, 394, 18, 2, 166, "装明拉手"),
        ("G01", "活动层板", 758, 385, 18, 3, 110, "前口封边"),
        *reversed(same),
    ]
    for filename, rows in ((OLD, old), (NEW, new)):
        with (root / filename).open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["编号", "名称", "长", "宽", "厚", "件数", "单价", "工艺"])
            writer.writerows(rows)


def _catalog(root):
    import ezdxf
    from ezdxf import zoom

    for changed, name in enumerate((CATALOG_OLD, CATALOG_NEW)):
        doc = ezdxf.new("R2018", units=4)
        doc.styles.add("CN", font="msyh.ttc")
        ms = doc.modelspace()

        def row(y, texts, space=ms):
            for n, text in enumerate(texts):
                space.add_text(text, dxfattribs={"insert": (100 * n, y), "style": "CN", "height": 10})

        row(630, ("书房  /  图纸目录",))
        row(568, ("01", "PL-01", "平面布置图", "A2", "1:50"))
        row(530, ("02", "EL-01", "书墙立面详图" if changed else "书墙立面图", "A2", "1:30"))
        row(
            492, ("03", "EL-03" if changed else "EL-02", "门套节点" if changed else "踢脚线节点", "A3", "1:5")
        )
        row(380, ("用材说明",))
        row(320, ("WD-02", "白橡饰面", "15mm" if changed else "12mm", "书墙", "B级"))
        row(282, ("CT 01", "瓷砖", "地面", "300*300", "A级"))
        row(160, ("设备预留",))
        row(105, ("W700*D500*H850" if changed else "W650*D500*H850",))
        zoom.extents(ms)
        doc.saveas(root / name)


def _correction(root):
    import ezdxf
    from ezdxf import zoom

    doc = ezdxf.new("R2018", units=4)
    doc.layers.add("部件拆单")
    doc.styles.add("CN", font="msyh.ttc")
    ms = doc.modelspace()
    for i, text in enumerate(
        (
            "玄光柜",
            "B01 左侧板 1800X400*18=1",
            "B02 右侧板 1800*400*18=1",
            "B03 未命名 764x385x18=3",
            "B04 背板 1800×800×9=1",
            "B05 踢脚板 764X80X18=1",
            "开槽 300*7*5=1",
        )
    ):
        ms.add_text(text, dxfattribs={"insert": (0, 780 - i * 82), "style": "CN", "height": 36})
    # 一块没有文字的加工轮廓，使用者可选择另加一个不打印标签。
    ms.add_lwpolyline(
        [(1150, 100), (1914, 100), (1914, 485), (1150, 485)], close=True, dxfattribs={"layer": "部件拆单"}
    )
    zoom.extents(ms)
    doc.saveas(root / CORRECTION)


def _wood(root):
    from .millwork.fields import example
    from .millwork.form import save_form
    from .millwork.interview import SAMPLE

    save_form(example(), root / WOOD)
    (root / NOTES).write_text(SAMPLE, encoding="utf-8-sig")


def create_examples(output: Path, kind: str = "all") -> Path:
    """按需生成一套练习文件，先写入临时目录，完成后整个目录一起移动。"""
    if kind not in {"all", "scan", "cabinet", "names", "trial", "compare", "catalog", "wood", "correction"}:
        raise ValueError("无法识别的练习类型。")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output, prefix=".cad-example-") as tmp:
        root = Path(tmp) / "data"
        root.mkdir()
        if kind in ("all", "scan"):
            from PIL import Image

            from .scans.demo import sample_scan

            with sample_scan() as image:
                image.save(root / IMAGE)
                with image.transpose(Image.Transpose.ROTATE_90) as second:
                    image.save(root / PDF, save_all=True, append_images=[second], resolution=220, quality=95)
        if kind in ("all", "cabinet"):
            from .cabinet.exchange import write_model

            write_model(cabinet_example(faulty=False), root / NORMAL)
            faulty = cabinet_example(faulty=True)
            write_model(faulty, root / ERRORS)
            _solids(root / SOLIDS, faulty)
        if kind in ("all", "cabinet", "trial"):
            _trial(root / TRIAL)
        if kind in ("all", "names"):
            _names(root)
        if kind in ("all", "compare"):
            _revisions(root)
        if kind in ("all", "catalog"):
            _catalog(root)
        if kind in ("all", "wood"):
            _wood(root)
        if kind in ("all", "correction"):
            _correction(root)
        if kind == "all":
            from .pipeline import sample_drawing

            sample_drawing(root / DEMO_NAME)
            (root / "练习说明.txt").write_text(GUIDE, encoding="utf-8-sig")
        for _ in range(10):
            dest = unused(output / "练习文件", folder=True)
            try:
                root.rename(dest)
                return dest
            except FileExistsError:
                continue
    raise OSError("无法保存练习文件，请更换输出目录。")
