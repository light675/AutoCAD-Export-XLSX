# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""项目内的设计经验。提议、审核、撤回和检索均保留来源，模型无权批准。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from uuid import uuid4

from .brief import Issue, _read
from .fields import INDEX
from .views import PENS

BOOK = "设计知识.json"
VERSION = "design-library-1"
KINDS = ("规范", "偏好", "案例", "修正")
# 现场尺寸、材料、复尺、安装与安全条件不允许由偏好补齐。
OPTIONAL = {
    "cabinets": {"shelves", "dividers", "doors", "gap", "hinge"},
    "cladding": {"pieces", "gap", "grain"},
    "casings": {"joint", "faces"},
}
COLORS = {"AX-" + k for k in PENS} | {"AX-DIM", "AX-TITLE", "AX-TEXT", "AX-ID", "AX-CUT", "AX-PART"}
FIELDS = {k: {f.key: f for f in s.fields} for k, s in INDEX.items()}
MAX_RULES = 2000


def _hash(value):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def _label(value, needed=False):
    if (
        not isinstance(value, str)
        or len(value) > 160
        or re.search(r"[\x00-\x1f\ud800-\udfff]", value)
        or (needed and not value.strip())
    ):
        raise ValueError("请填写简短的来源和原因，每项最多 160 字。")
    return value.strip()


def _value(kind, section, key, value):
    if section == "layers":
        if key not in COLORS or type(value) is not int or not 1 <= value <= 255:
            raise ValueError("只允许指定制图图层的 1 至 255 号索引色。")
        return value
    if section not in OPTIONAL or not isinstance(key, str) or key not in FIELDS[section]:
        raise ValueError("请指定支持的构件与字段。")
    field = FIELDS[section][key]
    if key not in OPTIONAL[section] and (
        kind != "规范" or field.kind not in ("mm", "count", "choice") or key in {"x", "z"}
    ):
        raise ValueError("现场尺寸、材料和安装条件不能由经验自动补齐。")
    result = _read(field, value)
    if result is None:
        raise ValueError("请填写有效的经验值。")
    return result


@dataclass(frozen=True)
class Rule:
    kind: str
    section: str
    field: str
    value: str | int | float
    source: str
    reason: str
    room: str = ""
    material: str = ""
    before: str | int | float | None = None
    key: str = ""
    version: int = 1
    status: str = "待审核"
    reviewer: str = ""

    def validated(self):
        if self.kind not in KINDS or self.status not in ("待审核", "已采用", "已撤回", "已替换"):
            raise ValueError("知识分类或状态不正确。")
        if type(self.version) is not int or self.version < 1 or not re.fullmatch("[0-9a-f]{16}", self.key):
            raise ValueError("知识编号或版本不正确。")
        if self.section == "layers" and (self.material or self.room):
            raise ValueError("图层色属于整张图，不能仅限某一房间或材料。")
        if self.kind == "修正" and self.before is None:
            raise ValueError("修正经验需要保留修改前的值。")
        args = self.kind, self.section, self.field
        old = _value(*args, self.before) if self.before is not None else None
        return replace(
            self,
            value=_value(*args, self.value),
            before=old,
            source=_label(self.source, True),
            reason=_label(self.reason, True),
            reviewer=_label(self.reviewer, self.status != "待审核"),
            room=_label(self.room),
            material=_label(self.material),
        )

    @property
    def rank(self):
        return (self.kind == "规范", bool(self.room) + bool(self.material), self.kind != "案例")

    @property
    def citation(self):
        return f"{self.kind} {self.source}（{self.key} v{self.version}）"


@dataclass(frozen=True)
class Knowledge:
    history: tuple[Rule, ...] = ()
    standards_only: bool = False

    @property
    def active(self):
        return tuple(
            r for r in self.history if r.status == "已采用" and (not self.standards_only or r.kind == "规范")
        )

    def for_design(self, use_preferences: bool):
        """关闭偏好不能绕过已采用的规范。没有规范时兼容既有无知识库的预览。"""
        if type(use_preferences) is not bool:
            raise ValueError("请明确是否使用设计偏好。")
        if use_preferences:
            return self
        standards = replace(self, standards_only=True)
        return standards if standards.active else None

    @property
    def digest(self):
        rows = [asdict(r) for r in self.active]
        return _hash(["standards", rows] if self.standards_only else rows)

    @property
    def revision(self):
        return _hash([asdict(r) for r in self.history])

    def propose(self, rule: Rule, *, replacing=""):
        if len(self.history) >= MAX_RULES:
            raise ValueError("知识条目已达上限，请另建项目。")
        old = [r.version for r in self.history if r.key == replacing]
        if replacing and (not old or any(r.key == replacing and r.status == "待审核" for r in self.history)):
            raise ValueError("旧知识不存在或已有修改待审核。")
        new = replace(
            rule,
            key=replacing or uuid4().hex[:16],
            version=max(old, default=0) + 1,
            status="待审核",
            reviewer="",
        ).validated()
        return Knowledge((*self.history, new))

    def decide(self, key, version, reviewer, *, accept: bool):
        reviewer = _label(reviewer, True)
        if type(accept) is not bool or type(version) is not int:
            raise ValueError("请明确审核决定与版本。")
        target = next((r for r in self.history if (r.key, r.version) == (key, version)), None)
        if not target or target.status not in (("待审核",) if accept else ("待审核", "已采用")):
            raise ValueError("该条目已变化，请刷新后再操作。")
        rows = []
        for r in self.history:
            if r == target:
                r = replace(r, status="已采用" if accept else "已撤回", reviewer=reviewer)
            elif accept and r.key == key and r.status == "已采用":
                r = replace(r, status="已替换")
            rows.append(r)
        return Knowledge(tuple(rows))

    def search(self, section="", room="", material=""):
        return sorted(
            (
                r
                for r in self.active
                if (not section or r.section == section)
                and (not r.room or r.room == room)
                and (not r.material or r.material == material)
            ),
            key=lambda r: r.rank,
            reverse=True,
        )

    def resolve(self, section, row, room, seen, add, issues):
        """规范只能校验明确值。优先使用本次资料，同级候选冲突时提问。"""
        code = row.get("id", "")
        options = self.search(section, room, row.get("material", ""))
        for key in sorted({r.field for r in options}):
            available = [r for r in options if r.field == key]
            best = [r for r in available if r.rank == available[0].rank]
            path = f"{section}.{code}.{key}"
            title = FIELDS[section][key].title if section != "layers" else key
            rules = [r for r in available if r.kind == "规范"]
            if rules:
                best = rules
            if (section, code, key) in seen:
                for r in rules:
                    if key in row and row[key] != r.value:
                        issues.append(
                            Issue(path, f"{code} 的{title}与{r.citation}要求的 {r.value} 不符。", "冲突")
                        )
                continue
            if len({r.value for r in best}) > 1:
                values = "、".join(f"{r.value}（{r.source}）" for r in best[:3])
                issues.append(Issue(path, f"{code} 的{title}有不同做法，{values}，请确认。", "冲突"))
            elif section == "layers" or key in OPTIONAL[section]:
                r = best[0]
                add(section, code, key, r.value, "knowledge", r.citation)


def _linked(path):
    return (
        path.is_symlink()
        or path.is_junction()
        or (
            path.exists()
            and getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        )
    )


def load_knowledge(output: Path) -> Knowledge:
    folder = Path(output)
    file = folder / BOOK
    try:
        if _linked(folder) or _linked(file) or (folder.exists() and not folder.is_dir()):
            raise ValueError
        if not file.exists():
            return Knowledge()
        info = file.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > 4 * 1024**2
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError
        obj = json.loads(file.read_text("utf8"))
        if obj.keys() != {"version", "history"} or obj["version"] != VERSION:
            raise ValueError
        if not isinstance(obj["history"], list) or len(obj["history"]) > MAX_RULES:
            raise ValueError
        rows = tuple(Rule(**raw).validated() for raw in obj["history"])
        unique = {(r.key, r.version) for r in rows}
        active = [r.key for r in rows if r.status == "已采用"]
        if len(unique) != len(rows) or len(set(active)) != len(active):
            raise ValueError
        return Knowledge(rows)
    except (OSError, TypeError, AttributeError, ValueError, RecursionError) as exc:
        raise ValueError("设计知识库损坏、过大或不是普通文件，请核对后再使用。") from exc


def save_knowledge(output: Path, book: Knowledge, previous: str):
    """仅供本机人工管理使用。并行修改时拒绝覆盖较新版本。"""
    output = Path(output)
    if not output.is_dir() or _linked(output):
        raise ValueError("请选择普通的项目成果目录。")
    if book.standards_only:
        raise ValueError("请使用完整知识库保存修改。")
    lock = output / ".knowledge.lock"
    try:
        guard = lock.open("x")
    except FileExistsError as exc:
        raise ValueError("知识库正在保存，请稍后刷新。") from exc
    try:
        if load_knowledge(output).revision != previous:
            raise ValueError("知识库已更新，请刷新后再操作。")
        data = {"version": VERSION, "history": [asdict(r.validated()) for r in book.history]}
        with tempfile.TemporaryDirectory(dir=output) as tmp:
            temp = Path(tmp) / BOOK
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), "utf8")
            if load_knowledge(temp.parent).revision != book.revision:
                raise ValueError("写入后知识版本不符。")
            os.replace(temp, output / BOOK)
    finally:
        guard.close()
        lock.unlink(missing_ok=True)


def learn_brief(after, source, reason, *, before=None):
    """从已验证案例或人工修正提取候选，刻意排除客户、项目名称、定位和现场尺寸。"""
    from .plan import plan_house

    new = plan_house(after).brief
    new.require()
    old = plan_house(before).brief if before is not None else None
    if old:
        old.require()
    rooms = {w["id"]: w["room"] for w in new.data["walls"]}
    for section, keys in OPTIONAL.items():
        original = {x["id"]: x for x in old.data[section]} if old else {}
        for row in new.data[section]:
            prior = original.get(row["id"])
            if old and not prior:
                continue
            for key in sorted(keys):
                if prior and row[key] == prior[key]:
                    continue
                yield Rule(
                    "修正" if old else "案例",
                    section,
                    key,
                    row[key],
                    source,
                    reason,
                    rooms[row["wall"]],
                    row["material"],
                    prior[key] if prior else None,
                )


def learn_layers(path, source, reason):
    """只采集本软件已知图层的可见索引色，其他图层名和文字不写入库。"""
    from drawing.cad_query import CadReader
    from drawing.contracts.formats import MAX_FILE
    from drawing.files import checksum

    path = Path(path)
    if (
        path.suffix.lower() != ".dxf"
        or _linked(path)
        or not path.is_file()
        or path.stat().st_nlink != 1
        or not 0 < path.stat().st_size <= MAX_FILE
    ):
        raise ValueError("请选择不超过 32 MiB、无链接的普通 DXF 文件。")
    digest = checksum(path)
    doc, mode, _ = CadReader().load(path, digest)
    if mode.endswith("recover") or _linked(path) or checksum(path) != digest:
        raise ValueError("请使用完整且未变化的 DXF。")
    for name in sorted(COLORS):
        if name in doc.layers:
            layer = doc.layers.get(name)
            if (
                not layer.is_off()
                and not layer.is_frozen()
                and not layer.dxf.hasattr("true_color")
                and 1 <= layer.color <= 255
            ):
                yield Rule("案例", "layers", name, layer.color, source, reason)
