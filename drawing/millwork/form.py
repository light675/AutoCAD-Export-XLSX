# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可填写的原生 Word 需求书。生成端使用 python-docx，读取端只接受标记字段。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from defusedxml import ElementTree as ET

from drawing.files import publish_copy

from .fields import INDEX, MAX_ROWS, PROJECT, SECTIONS, VERSION, WALLS, template

WORD_TEMPLATE = "全屋木作需求书.docx"
NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
TAG = re.compile(r"wood/([a-z]+)/([0-9]{1,3})/([a-z_]+)")
LIMIT = 8 * 1024 * 1024
PROMPTS = ("待填写", "请选择", "选填", "未填写")
HELP = {
    "cladding": (
        "护墙板的定位以整个区域的左下角为准。宽度含分缝，分格数填写总格数，分缝填写相邻两格之间的净距。",
        "选择“拆板”时，程序在门套、柜体和避让区周围分出矩形板。选择“报冲突”时，重叠会阻止试画。分格不等宽时，把区域分成多条记录。",
        "请确认纹理方向和分缝位置。遇不规则洞口、拼花或连续对纹时，请在项目补充要求中注明，并人工深化。",
    ),
    "casings": (
        "门套从完成地面起算。左距、宽和高填写毛洞数据，墙厚填写洞口处的完成厚度。安装缝留在左、右和顶部。",
        "两侧套线向外延伸，顶套线向上延伸。选择“顶压侧”时横板通长，选择“侧夹顶”时两块立板通长。面数只影响套线。",
        "开启方向以正对本墙的观察者为准。门扇只标示开启方向，出图范围为筒子板和套线。请另行复核门扇、合页与通道。",
    ),
    "cabinets": (
        "按成品外廓填宽、高和总深，含背板和门板。竖隔板填总数，层板填每格数量。",
        "侧板包顶底，背板外贴，层板等距，柜门交替铰接。没有的项目填 0，无门时铰链选“无”。",
        "核对柜深、分格与开启净空。抽屉、异形件和五金孔位需单独确认。",
    ),
    "obstacles": (
        "按开关、插座、管线或检修口的外包矩形填写。左距和底高从所在墙面的左下角量取。净距会向四周扩展，无额外留量时填 0。",
        "请检查所有墙号和构件编号是否唯一，确认门洞、柜体、护墙板与开关位置。未使用的记录整组留空。",
        "导入后先核对缺项，再选一个构件试画。查看校样末页，认可后由本人填写确认码和姓名。改动需求或试画文件后需要重新试画。",
    ),
}


def _data(payload):
    if not isinstance(payload, dict) or payload.get("version", VERSION) != VERSION:
        raise ValueError("无法识别需求书版本。")
    if payload.keys() - INDEX.keys() - {"version"}:
        raise ValueError("存在未知分组，不能丢弃内容。")
    result = template()
    for s in SECTIONS:
        raw = payload.get(s.key, result[s.key])
        rows = [raw] if s is PROJECT else raw
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise ValueError(f"{s.title}最多填写 {MAX_ROWS} 行。")
        for r in rows:
            if not isinstance(r, dict) or r.keys() - set(s.names()):
                raise ValueError(s.title + "存在未知字段。")
            if any(
                v is not None
                and (
                    type(v) not in (int, float, str)
                    or len(str(v)) > 1000
                    or re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", str(v))
                )
                for v in r.values()
            ):
                raise ValueError(s.title + "中有过长文字或无效字段。")
        result[s.key] = raw
    return result


def _node(name, **attrs):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    n = OxmlElement("w:" + name)
    for k, v in attrs.items():
        n.set(qn("w:" + k), str(v))
    return n


def _font(element, size=12, bold=False):
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    element.font.name = "Times New Roman"
    element.font.size = Pt(size)
    element.font.bold = bold
    element.font.color.rgb = RGBColor.from_string("000000")
    props = element._element.get_or_add_rPr()
    faces = props.rFonts
    for key in list(faces.attrib):
        if "theme" in key.lower():
            del faces.attrib[key]
    faces.set(qn("w:eastAsia"), "宋体")
    faces.set(qn("w:cs"), "Times New Roman")
    return element


def _cell(cell, shade=""):
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.shared import Pt

    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    if shade:
        cell._tc.get_or_add_tcPr().append(_node("shd", val="clear", fill=shade))
    p = cell.paragraphs[0]
    fmt = p.paragraph_format
    fmt.line_spacing = 1.08
    fmt.space_before = fmt.space_after = Pt(0)
    return p


def _table(doc, n, widths, padding=72):
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.shared import Pt

    t = doc.add_table(rows=n, cols=len(widths))
    t.autofit = False
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    prop = t._tbl.tblPr
    borders = _node("tblBorders")
    for side in ("top", "bottom", "left", "right", "insideH", "insideV"):
        borders.append(_node(side, val="single", sz=5, color="D9D9D9"))
    prop.append(borders)
    pad = _node("tblCellMar")
    for side in ("top", "bottom", "left", "right"):
        pad.append(_node(side, w=padding if side in ("top", "bottom") else 114, type="dxa"))
    prop.append(pad)
    for col, w in zip(t.columns, widths):
        col.width = Pt(w)
    for row in t.rows:
        props = row._tr.get_or_add_trPr()
        props.append(_node("cantSplit"))
        for cell, w in zip(row.cells, widths):
            cell.width = Pt(w)
    return t


class Form:
    def __init__(self, payload):
        from docx import Document
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches, Pt

        self.doc = doc = Document()
        self.data = _data(payload)
        self.sequence = 0
        page = doc.sections[0]
        page.page_width = Inches(8.5)
        page.page_height = Inches(11)
        page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Inches(1)
        page.footer_distance = Inches(0.5)
        for style, size, bold in (
            ("Normal", 12, False),
            ("Title", 18, True),
            ("Heading 1", 15, True),
            ("Heading 2", 12, True),
            ("Footer", 11, False),
        ):
            node = _font(doc.styles[style], size, bold)
            fmt = node.paragraph_format
            fmt.space_before = Pt(10 if "Heading" in style else 0)
            fmt.space_after = Pt(6)
            fmt.line_spacing = 1.1
            for b in node._element.xpath("./w:pPr/w:pBdr|./w:rPr/w:spacing"):
                b.getparent().remove(b)
        footer = page.footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        footer._p.append(_node("fldSimple", instr="PAGE"))
        meta = doc.core_properties
        meta.title = "全屋木作出图需求书"
        meta.author = "图纸出表"
        meta.last_modified_by = ""
        meta.subject = "护墙板、门套、柜体和现场避让"
        meta.comments = ""
        meta.keywords = VERSION
        meta.created = meta.modified = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def entry(self, p, s, i, f, value):
        from docx.shared import RGBColor

        self.sequence += 1
        control = _node("sdt")
        props = _node("sdtPr")
        control.append(props)
        props.append(_node("alias", val=f"{s.title} {i + 1} {f.title}"))
        props.append(_node("tag", val=f"wood/{s.key}/{i}/{f.key}"))
        props.append(_node("id", val=160000 + self.sequence))
        props.append(_node("lock", val="sdtLocked"))
        empty = value is None or str(value).strip() == ""
        label = "请选择" if f.choices else "待填写" if f.required else "选填"
        if f.choices:
            dropdown = _node("dropDownList")
            for item in (label, *f.choices):
                dropdown.append(_node("listItem", displayText=item, value=item))
            props.append(dropdown)
        else:
            props.append(_node("text", multiLine="0"))
        content = _node("sdtContent")
        run = _font(p.add_run(label if empty else str(value)), 11.5)
        if empty:
            run.font.color.rgb = RGBColor.from_string("58697A")
        content.append(run._r)
        control.append(content)
        p._p.append(control)

    def card(self, s, i, record):
        t = _table(
            self.doc, len(s.fields) // 2, (94, 140, 94, 140), padding=46 if s.key == "cabinets" else 68
        )
        for n, f in enumerate(s.fields):
            r, c = divmod(n, 2)
            p = _cell(t.cell(r, 2 * c), "EAF0F5")
            _font(p.add_run(f.label), 11, True)
            p = _cell(t.cell(r, 2 * c + 1))
            self.entry(p, s, i, f, record.get(f.key))

    def first(self):
        doc = self.doc
        doc.add_paragraph("全屋木作出图需求书", "Title")
        doc.add_paragraph(
            "面向墙体，以墙面左下角为原点。X 向右，Z 向上。所有长度均以毫米填写。标有 * 的字段在使用这条记录时必填，未确定的尺寸请留空。"
        )
        doc.add_heading("项目资料", 1)
        self.card(PROJECT, 0, self.data["project"])
        doc.add_heading("墙面定位", 1)
        doc.add_paragraph(
            "每面墙填写一行，房间和墙面位置要能区分。前方净空从墙面量至对面障碍物。墙号与构件编号用字母开头，如 W01 和 C01。"
        )
        walls = self.data["walls"]
        n = max(4, len(walls))
        t = _table(doc, n + 1, (60, 78, 95, 64, 67, 104))
        t.rows[0]._tr.get_or_add_trPr().append(_node("tblHeader"))
        for j, f in enumerate(WALLS.fields):
            p = _cell(t.cell(0, j), "EAF0F5")
            _font(p.add_run(f.label), 11, True)
            p.paragraph_format.keep_with_next = True
            for i in range(n):
                val = walls[i].get(f.key) if i < len(walls) else None
                self.entry(_cell(t.cell(i + 1, j)), WALLS, i, f, val)
        doc.add_heading("填写与导入", 2)
        doc.add_paragraph(
            "单击“待填写”替换文字，单击“请选择”打开选项。后续各页按需填写。保留表格和控件，另存为 DOCX 后在“全屋出图”导入。记录不够时，可在软件中添加。"
        )

    def group(self, s):
        rows = self.data[s.key]
        page_size = 3 if s.key == "obstacles" else 2
        for start in range(0, max(1, len(rows)), page_size):
            h = self.doc.add_heading(s.title + ("（续）" if start else ""), 1)
            h.paragraph_format.page_break_before = True
            h.paragraph_format.space_before = 0
            h1, h2, h3 = HELP[s.key]
            self.doc.add_paragraph(h1)
            self.doc.add_paragraph(h2)
            for i in range(start, start + page_size):
                if i >= MAX_ROWS:
                    break
                self.doc.add_heading(f"{s.title} {i + 1}", 2)
                self.card(s, i, rows[i] if i < len(rows) else {})
            self.doc.add_heading("校样与确认" if s.key == "obstacles" else "核对要点", 2)
            self.doc.add_paragraph(h3)

    def bytes(self):
        self.first()
        for s in SECTIONS[2:]:
            self.group(s)
        output = BytesIO()
        self.doc.save(output)
        return output.getvalue()


def save_form(payload: dict, path: Path):
    if path.suffix.lower() != ".docx":
        raise ValueError("请将需求书保存为 DOCX。")
    data = Form(payload).bytes()
    return publish_copy(path, lambda file: file.write_bytes(data))


def _read_doc(data):
    try:
        with ZipFile(BytesIO(data)) as z:
            members = z.infolist()
            if (
                len(members) > 512
                or sum(r.file_size for r in members) > 32 * 1024 * 1024
                or sum(r.filename == "word/document.xml" for r in members) != 1
                or z.getinfo("word/document.xml").file_size > 16 * 1024 * 1024
            ):
                raise ValueError("文档大小或内部结构超限。")
            root = ET.fromstring(z.read("word/document.xml"), forbid_dtd=True)
    except (BadZipFile, KeyError, RuntimeError, ET.ParseError, OSError, ValueError) as exc:
        raise ValueError("无法读取需求书内容。请使用软件生成的 DOCX，并保留原始控件。") from exc
    if any(root.find(".//" + NS + name) is not None for name in ("ins", "del", "moveFrom", "moveTo")):
        raise ValueError("需求书还含有修订。请先核对并处理修订后再导入。")
    sections = {s.key: {} for s in SECTIONS}
    for control in root.iter(NS + "sdt"):
        tag = control.find(NS + "sdtPr/" + NS + "tag")
        if tag is None:
            continue
        key = tag.get(NS + "val", "")
        if not key.startswith("wood/"):
            continue
        match = TAG.fullmatch(key)
        if not match:
            raise ValueError("表单字段标记已变化，请重新导出。")
        section, n, name = match.groups()
        i = int(n)
        if (
            section not in INDEX
            or name not in INDEX[section].names()
            or i >= MAX_ROWS
            or section == "project"
            and i
        ):
            raise ValueError("表单字段不受支持，请使用当前模板。")
        record = sections[section].setdefault(i, {})
        if name in record:
            raise ValueError("需求书有重复控件，请在软件中增加记录。")
        content = control.find(NS + "sdtContent")
        value = "" if content is None else "".join(e.text or "" for e in content.iter(NS + "t")).strip()
        record[name] = "" if value in PROMPTS else value
    result = template()
    for s in SECTIONS:
        rows = sections[s.key]
        if (
            not rows
            or sorted(rows) != list(range(len(rows)))
            or any(row.keys() != set(s.names()) for row in rows.values())
        ):
            raise ValueError(s.title + "存在缺失的字段控件，请检查是否删除了表格或使用了不兼容的编辑器。")
        values = [{k: v for k, v in rows[i].items() if v} for i in sorted(rows)]
        result[s.key] = values[0] if s is PROJECT else [r for r in values if r]
    return _data(result)


def load_form(path: Path):
    if path.stat().st_size > LIMIT:
        raise ValueError("需求书超过 8 MB，请移除照片后重试。")
    data = path.read_bytes()
    if path.suffix.lower() == ".docx":
        return _read_doc(data)
    if path.suffix.lower() == ".json":
        from drawing.contracts.codec import decode

        return _data(decode(data.removeprefix(b"\xef\xbb\xbf")))
    raise ValueError("请使用需求书 DOCX 或 JSON。")


def save_json(payload: dict, path: Path):
    if path.suffix.lower() != ".json":
        raise ValueError("请将需求数据保存为 JSON。")
    text = json.dumps(_data(payload), ensure_ascii=False, indent=2, allow_nan=False)
    return publish_copy(path, lambda file: file.write_text(text, encoding="utf-8"))
