# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""独立的虚构样例，不从用户项目复制图纸、材料或偏好。"""

from __future__ import annotations

from pathlib import Path

import ezdxf
from ezdxf import zoom

from drawing.millwork.workflow import stage

REFERENCE = "玄关立面.dxf"
MATERIALS = "玄关用料.csv"
REQUEST = "做2扇门，每格3层板，首扇铰链左"


def create_example(output: Path):
    with stage(output, "玄关练习") as (folder, dest):
        doc = ezdxf.new("R2018", units=4)
        doc.styles.add("Practice", font="msyh.ttc")
        m = doc.modelspace()
        for layer, color, x, z, w, h in (
            ("墙面 W01", 8, 0, 0, 3200, 2650),
            ("柜体 C01", 4, 150, 0, 1180, 2350),
        ):
            doc.layers.add(layer, color=color)
            m.add_lwpolyline(
                [(x, z), (x + w, z), (x + w, z + h), (x, z + h)], close=True, dxfattribs={"layer": layer}
            )
        doc.layers.add("项目说明", color=7)
        for text, x, y, size in (
            ("项目名称 玄关设计练习，需求版次 A01，尺寸依据 方案", 0, 2840, 62),
            ("墙面 W01，房间 玄关，墙面位置 右墙，前方净空 2900", 0, 2710, 46),
            ("柜体 C01，深 580，竖隔板数 1，门缝 2", 1470, 1830, 52),
            ("立面参考   ·   单位 mm", 1470, 1620, 51),
            ("仅用于软件练习", 1470, 1480, 42),
        ):
            m.add_text(
                text, height=size, dxfattribs={"style": "Practice", "layer": "项目说明"}
            ).set_placement((x, y))
        zoom.extents(m, factor=1.12)
        doc.saveas(folder / REFERENCE)
        (folder / MATERIALS).write_text(
            "构件编号,材质,板厚(mm),背板厚,原板长,原板宽\nC01,浅橡木,18,9,2800,1220\n", "utf-8-sig"
        )
        (folder / "练习说明.txt").write_text(
            f"选择自主绘制，添加此处的参考图和用料表。输入“{REQUEST}”。\n"
            "还可以在末尾加上“，宽 1200”检查冲突提示。参考图实际宽度为 1180 mm。\n"
            "样板间仅供练习，未经现场复尺。",
            "utf8",
        )
    return dest
