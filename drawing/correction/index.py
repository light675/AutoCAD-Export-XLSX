# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""逐组读取 ASCII DXF。记录字节偏移与唯一句柄，其他对象无需重写或反序列化。"""

from __future__ import annotations

import hashlib
import math
import mmap
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

TEXT_TYPES = {b"TEXT", b"MTEXT", b"ATTRIB"}
TYPES = {*TEXT_TYPES, b"LWPOLYLINE"}
DETAILS = {
    b"HEADER": set(),
    b"ENTITIES": TYPES | {b"INSERT"},
    b"TABLES": {b"TABLE", b"ENDTAB", b"LAYER", b"BLOCK_RECORD", b"STYLE"},
}
HEX = re.compile(rb"[A-F0-9]{1,16}")
MODERN = {"AC1021", "AC1024", "AC1027", "AC1032"}


@dataclass(frozen=True, slots=True)
class Tag:
    code: int
    value: bytes
    begin: int
    end: int


@dataclass(frozen=True, slots=True)
class Entity:
    kind: str
    handle: str
    owner: str
    layer: str
    coord: tuple[float, float, float]
    text: Tag | None = None
    field_name: str = ""
    ring: tuple[tuple[float, float], ...] = ()


@dataclass
class Index:
    path: Path
    digest: str
    newline: bytes
    version: str = ""
    units: int = 0
    seed: Tag | None = None
    layer_count: Tag | None = None
    layer_owner: str = ""
    layer_end: int = 0
    entity_end: int = 0
    plot_style: str = ""
    model_owner: str = ""
    # 层名比较忽略大小写。只有模型空间的独立轮廓可以生成新文字。
    layers: dict[str, bool] = field(default_factory=dict)
    styles: list[str] = field(default_factory=list)
    handles: Counter = field(default_factory=Counter)
    entity_counts: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)
    texts: list[Entity] = field(default_factory=list)
    shapes: list[Entity] = field(default_factory=list)
    anchors: list[tuple[str, float, float]] = field(default_factory=list)
    model_inserts: set[str] = field(default_factory=set)
    max_handle: int = 0


def file_hash(path: Path):
    with Path(path).open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def _one(tags, code):
    return next((t for t in tags if t.code == code), None)


def _s(tags, code, default=""):
    found = _one(tags, code)
    return found.value.decode("utf-8", "strict").strip() if found else default


def _num(tags, code, default="0"):
    n = float(_s(tags, code, default))
    if not math.isfinite(n) or abs(n) > 1e12:
        raise ValueError("坐标值异常")
    return n


def _owner(tags):
    # 跳过反应器 / 扩展字典中的 330 指针。
    block = 0
    for tag in tags:
        if tag.code == 102:
            block += 1 if tag.value.strip().startswith(b"{") else -1
        if not block and tag.code == 330:
            return tag.value.strip().decode("ascii").upper()
    return ""


def _header(index, tags):
    for tag, value in zip(tags, tags[1:]):
        if tag.code != 9:
            continue
        var = tag.value.strip()
        if var == b"$ACADVER":
            index.version = value.value.strip().decode("ascii")
        elif var == b"$INSUNITS":
            index.units = int(value.value.strip())
        elif var == b"$HANDSEED" and value.code == 5:
            index.seed = value
    if index.version not in MODERN:
        raise ValueError("仅支持 AutoCAD 2007 及以上的 UTF-8 文本 DXF。请先另存新版 DXF。")


def _entity(index, kind, handle, tags, parent_insert=""):
    if not handle:
        index.skipped["对象没有句柄"] += 1
        return
    try:
        layer = _s(tags, 8, "0")
        owner = _owner(tags)
        if kind == b"ATTRIB":
            # 老导出器会把 330 写成模型空间，实际父块由 INSERT / ATTRIB / SEQEND 序列决定。
            if (
                not parent_insert
                or owner not in (parent_insert, index.model_owner)
                or parent_insert not in index.model_inserts
            ):
                index.skipped["未能唯一确认属性所属块"] += 1
                return
            owner = parent_insert
        x, y, z = (_num(tags, k) for k in (10, 20, 30))
        if kind in TEXT_TYPES:
            index.anchors.append((owner, x, y))
        if int(_num(tags, 60)) != 0 or kind == b"ATTRIB" and int(_num(tags, 70)) & 1:
            index.skipped["不可见对象"] += 1
            return
        if not index.layers.get(layer.casefold(), False):
            index.skipped["冻结、关闭、锁定、外部或未定义图层"] += 1
            return
        is_attribute = kind == b"ATTRIB" and owner in index.model_inserts
        if not owner or int(_num(tags, 67)) == 1 or (owner != index.model_owner and not is_attribute):
            index.skipped["非模型空间"] += 1
            return
        if any(abs(_num(tags, k)) > 1e-7 for k in (210, 220)) or abs(_num(tags, 230, "1") - 1) > 1e-7:
            index.skipped["非默认挤出方向"] += 1
            return
        label = kind.decode()
        if kind in TEXT_TYPES:
            if any(t.code == 3 for t in tags) or sum(t.code == 1 for t in tags) != 1:
                index.skipped["分段长文本、嵌入对象或缺失文本"] += 1
                return
            text = _one(tags, 1)
            value = text.value.decode("utf8")
            if "%<" in value or ">%" in value or "\x00" in value or len(value) > 250:
                index.skipped["字段表达式、超长文本或无效字符"] += 1
                return
            index.texts.append(Entity(label, handle, owner, layer, (x, y, z), text, _s(tags, 2)))
            return
        if not int(_num(tags, 70)) & 1 or int(_num(tags, 90)) != 4:
            return
        if any(t.code == 42 and abs(float(t.value)) > 1e-12 for t in tags):
            return
        xx = [float(t.value) for t in tags if t.code == 10]
        yy = [float(t.value) for t in tags if t.code == 20]
        if len(xx) != 4 or len(yy) != 4 or not all(math.isfinite(v) and abs(v) < 1e12 for v in xx + yy):
            return
        ring = tuple(zip(xx, yy))
        if any(
            (abs(a[0] - b[0]) > 0.001) == (abs(a[1] - b[1]) > 0.001)
            for a, b in zip(ring, ring[1:] + ring[:1])
        ):
            return
        if len(set(ring)) != 4:
            return
        cx = (max(xx) + min(xx)) / 2
        cy = (max(yy) + min(yy)) / 2
        index.shapes.append(Entity(label, handle, owner, layer, (cx, cy, _num(tags, 38)), ring=ring))
    except (ValueError, UnicodeError):
        index.skipped["几何信息或编码异常"] += 1


def _records(data, index):
    curr = b""
    section = b""
    active_table = ""
    parent_insert = ""
    tags = []
    handle = ""
    keep = False
    seen_sections = set()
    done = False
    while True:
        start = data.tell()
        code_line = data.readline()
        if not code_line:
            break
        if len(code_line) > 256:
            raise ValueError(f"DXF 组码异常，偏移 {start}。")
        raw = data.readline()
        if not raw or len(raw) > 8 * 1024 * 1024:
            raise ValueError(f"DXF 组值异常，偏移 {start}。")
        try:
            code = int(code_line)
        except ValueError as exc:
            raise ValueError(f"文本 DXF 组码无效，偏移 {start}。") from exc
        if code == 0:
            if curr == b"SECTION":
                section = _s(tags, 2).encode("ascii")
                if section in (b"ENTITIES", b"TABLES", b"HEADER") and section in seen_sections:
                    raise ValueError("DXF 分区重复，不适合直接校订。")
                seen_sections.add(section)
                if section == b"HEADER":
                    _header(index, tags)
            elif section == b"TABLES":
                if curr == b"TABLE":
                    active_table = _s(tags, 2)
                    if active_table == "LAYER":
                        index.layer_owner = handle
                        index.layer_count = _one(tags, 70)
                elif curr == b"ENDTAB":
                    active_table = ""
                elif curr == b"LAYER" and active_table == "LAYER":
                    name = _s(tags, 2)
                    locked = int(_num(tags, 70)) & (1 | 4 | 16 | 32) or _num(tags, 62) < 0 or "|" in name
                    key = name.casefold()
                    index.layers[key] = not locked and key not in index.layers
                    if key == "0":
                        index.plot_style = _s(tags, 390)
                elif curr == b"BLOCK_RECORD" and _s(tags, 2).casefold() == "*model_space":
                    index.model_owner = handle
                elif curr == b"STYLE" and _s(tags, 2):
                    index.styles.append(_s(tags, 2))
            elif section == b"ENTITIES" and curr not in (b"ENDSEC", b"SECTION"):
                index.entity_counts[curr.decode("ascii", "replace")] += 1
                if curr != b"ATTRIB":
                    parent_insert = ""
                if (
                    curr == b"INSERT"
                    and _owner(tags) == index.model_owner
                    and handle
                    and int(_num(tags, 60)) == 0
                    and index.layers.get(_s(tags, 8, "0").casefold(), False)
                ):
                    index.model_inserts.add(handle)
                    if int(_num(tags, 66)) == 1:
                        parent_insert = handle
                if curr in TYPES:
                    _entity(index, curr, handle, tags, parent_insert)
            if curr == b"ENDSEC":
                section = b""
            curr = raw.strip().upper()
            if curr == b"EOF":
                done = True
                break
            if curr == b"ENDTAB" and active_table == "LAYER":
                index.layer_end = start
            if curr == b"ENDSEC" and section == b"ENTITIES":
                index.entity_end = start
            tags = []
            handle = ""
            keep = curr == b"SECTION" or curr in DETAILS.get(section, ())
            continue
        # SORTENTSTABLE 的后续 5 是排序键，不能再次登记为对象句柄。
        # DIMSTYLE 自有句柄存储在 105，其他对象取首个 5。
        if not handle and curr != b"SECTION" and code == (105 if curr == b"DIMSTYLE" else 5):
            value = raw.strip().upper()
            if HEX.fullmatch(value):
                entry = value.decode()
                index.handles[entry] += 1
                index.max_handle = max(index.max_handle, int(value, 16))
                if not handle:
                    handle = entry
        if keep:
            begin = data.tell() - len(raw)
            value = raw.rstrip(b"\r\n")
            tags.append(Tag(code, value, begin, begin + len(value)))
            if len(tags) > 200000:
                raise ValueError("单个对象字段过多，建议先拆分图纸。")
    if not done or not index.entity_end or not index.model_owner or not index.version:
        raise ValueError("DXF 缺少完整的实体段、模型空间或文件结束标记，不能安全修改。")


def read_index(path: Path) -> Index:
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() != ".dxf" or not path.is_file():
        raise ValueError("请选择真实的 DXF 文件。")
    if not 40 < path.stat().st_size <= 1024 * 1024 * 1024:
        raise ValueError("只接受 1 GiB 以内、结构完整的文本 DXF。")
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:18].startswith(b"AutoCAD Binary DXF") or b"\0" in data[:2048]:
            raise ValueError("暂不支持二进制 DXF，请先另存为 UTF-8 文本 DXF。")
        digest = hashlib.sha256(data).hexdigest()
        obj = Index(path, digest, b"\r\n" if b"\r\n" in data[:128] else b"\n")
        _records(data, obj)
    for field_name in ("texts", "shapes"):
        group = getattr(obj, field_name)
        valid = [item for item in group if obj.handles[item.handle] == 1 and obj.handles[item.owner] == 1]
        if len(valid) != len(group):
            obj.skipped["句柄不唯一"] += len(group) - len(valid)
        setattr(obj, field_name, valid)
    # 其他重复句柄可能属于字典或图纸空间，仍提示核查。
    repeated = sum(n > 1 for n in obj.handles.values())
    if repeated:
        obj.skipped["文件已有重复句柄（种）"] = repeated
    if file_hash(path) != digest:
        raise ValueError("扫描时文件发生变化，请重新分析。")
    return obj
