# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""Word 需求书、桌面编辑器和 AI 工具共用的字段。位置均为面对墙面时的左下角。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    key: str
    title: str
    kind: str = "mm"
    required: bool = True
    choices: tuple[str, ...] = ()

    @property
    def label(self):
        return self.title + (" *" if self.required else "")


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    hint: str
    fields: tuple[Field, ...]

    def names(self):
        return tuple(f.key for f in self.fields)


def text(key, title, required=True):
    return Field(key, title, "text", required)


def choose(key, title, *values):
    return Field(key, title, "choice", True, values)


CODE = Field("id", "编号", "id")
WALL = Field("wall", "墙号", "id")
X = Field("x", "左距 X")
Z = Field("z", "底高 Z")
WIDTH = Field("width", "宽度")
HEIGHT = Field("height", "高度")
MATERIAL = text("material", "材质饰面")
GRAIN = choose("grain", "纹理", "竖纹", "横纹", "不限")
NOTES = text("notes", "补充要求", False)
PROJECT = Section(
    "project",
    "项目资料",
    "每份需求书对应一个项目和一个版次。所有尺寸均按毫米填写。",
    (
        text("title", "项目名称"),
        text("revision", "需求版次"),
        text("company", "出图单位", False),
        text("customer", "客户称呼", False),
        text("surveyor", "复尺人", False),
        choose("measurement", "尺寸依据", "复尺", "方案"),
        Field("stock_length", "原板长"),
        Field("stock_width", "原板宽"),
        text("finish", "收口与封边", False),
        NOTES,
    ),
)
WALLS = Section(
    "walls",
    "墙面定位",
    "面向墙体，左下角为原点，向右为 X，向上为 Z。前方净空从墙面至对面障碍物量取。",
    (
        Field("id", "墙号", "id"),
        text("room", "房间"),
        text("face", "墙面位置"),
        WIDTH,
        Field("height", "净高"),
        Field("clear_depth", "前方净空"),
    ),
)
CLADDING = Section(
    "cladding",
    "护墙板",
    "按等宽竖向分格。遇门套、柜体和避让区时按选择拆成矩形板。",
    (
        CODE,
        WALL,
        X,
        Z,
        WIDTH,
        HEIGHT,
        Field("thickness", "板厚"),
        Field("pieces", "分格数", "count"),
        Field("gap", "分缝"),
        choose("cutouts", "遇障碍", "拆板", "报冲突"),
        GRAIN,
        MATERIAL,
    ),
)
CASINGS = Section(
    "casings",
    "门套",
    "填毛洞尺寸，底部从地面起算。安装缝留在上、左、右三面，套线向外延伸。",
    (
        CODE,
        WALL,
        Field("x", "毛洞左距"),
        Field("width", "毛洞宽"),
        Field("height", "毛洞高"),
        Field("depth", "墙厚"),
        Field("lining", "筒子板厚"),
        Field("gap", "安装缝"),
        Field("trim", "套线宽"),
        Field("trim_thickness", "套线厚"),
        choose("faces", "套线面数", "单面", "双面"),
        choose("joint", "接法", "顶压侧", "侧夹顶"),
        choose("swing", "开启方向", "左内开", "右内开", "左外开", "右外开", "无门扇"),
        MATERIAL,
    ),
)
CABINETS = Section(
    "cabinets",
    "柜体",
    "外廓含门板和背板。侧包顶底，外贴背板，每格层板等距，门扇从左起交替铰接。",
    (
        CODE,
        WALL,
        X,
        Z,
        WIDTH,
        HEIGHT,
        Field("depth", "总深"),
        Field("thickness", "板厚"),
        Field("back", "背板厚"),
        Field("dividers", "竖隔板数", "count"),
        Field("shelves", "每格层板数", "count"),
        Field("doors", "门扇数", "count"),
        Field("gap", "门缝"),
        choose("hinge", "首扇铰链", "左", "右", "无"),
        MATERIAL,
        NOTES,
    ),
)
OBSTACLES = Section(
    "obstacles",
    "固定避让区",
    "填写开关、插座、管线和检修口的外包矩形。净距向四周扩展。没有避让区时留空。",
    (
        CODE,
        WALL,
        X,
        Z,
        WIDTH,
        HEIGHT,
        Field("margin", "净距"),
        text("name", "用途"),
    ),
)
SECTIONS = (PROJECT, WALLS, CLADDING, CASINGS, CABINETS, OBSTACLES)
INDEX = {s.key: s for s in SECTIONS}
MAX_ROWS = 80
VERSION = "woodwork-1"


def template():
    return {"version": VERSION, **{s.key: {} if s is PROJECT else [] for s in SECTIONS}}


def field_guide():
    return {
        "version": VERSION,
        "unit": "mm",
        "origin": "面对墙面左下角，X 向右，Z 向上。",
        "sections": [
            {
                "key": s.key,
                "title": s.title,
                "hint": s.hint,
                "repeat": s is not PROJECT,
                "fields": [
                    {
                        "key": f.key,
                        "title": f.title,
                        "kind": f.kind,
                        "required": f.required,
                        **({"choices": list(f.choices)} if f.choices else {}),
                    }
                    for f in s.fields
                ],
            }
            for s in SECTIONS
        ],
    }


def example():
    """虚构的客餐厅两面墙，包含门套、柜体和插座开口。"""

    def row(section, *args):
        return dict(zip(section.names(), args, strict=True))

    return {
        "version": VERSION,
        "project": row(
            PROJECT,
            "梧桐里样板间",
            "A01",
            "示例木作",
            "样例客户",
            "",
            "方案",
            2800,
            1220,
            "见光边同色封边",
            "演示尺寸，仅供流程验证",
        ),
        "walls": [
            row(WALLS, "W01", "玄关", "入户右侧", 4850, 2600, 2900),
            row(WALLS, "W02", "餐厅", "餐桌后墙", 3100, 2600, 2400),
        ],
        "cladding": [
            row(CLADDING, "H01", "W01", 40, 80, 4760, 2350, 12, 5, 4, "拆板", "竖纹", "浅橡木饰面"),
            row(CLADDING, "H02", "W02", 40, 1000, 3020, 1340, 12, 4, 4, "报冲突", "竖纹", "浅橡木饰面"),
        ],
        "casings": [
            row(
                CASINGS,
                "T01",
                "W01",
                390,
                920,
                2140,
                230,
                18,
                8,
                68,
                12,
                "双面",
                "顶压侧",
                "左外开",
                "同色木饰面",
            )
        ],
        "cabinets": [
            row(CABINETS, "C01", "W01", 3180, 0, 1540, 2350, 580, 18, 9, 1, 3, 4, 2, "左", "暖白哑光", ""),
            row(CABINETS, "C02", "W02", 150, 0, 2700, 900, 420, 18, 9, 2, 1, 6, 2, "左", "暖白哑光", ""),
        ],
        "obstacles": [row(OBSTACLES, "K01", "W01", 2100, 900, 150, 86, 12, "插座")],
    }
