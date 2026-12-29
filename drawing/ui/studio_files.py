# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""当前窗口的对话、附件和项目边界。不会把聊天或凭据保存到用户配置。"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from drawing.contracts.formats import MAX_FILE, SOURCE, TABLE
from drawing.files import checksum, publish_copy
from drawing.mcp.workspace import JOB, Workspace, _ordinary
from drawing.millwork.workflow import DRAWING_DWG, DRAWING_DXF, SAMPLE_DXF, SAMPLE_PDF
from drawing.sketch.service import DRAWING

DIAGRAMS = SOURCE - TABLE
FORMATS = "图纸或用料表 (" + " ".join("*" + s for s in sorted(SOURCE)) + ")"
JOB_FILES = {"绘图草案": DRAWING, "局部试画": SAMPLE_DXF, "全屋出图": DRAWING_DXF}


@dataclass(frozen=True)
class Attachments:
    root: Path | None = None
    source: str = ""
    materials: str = ""

    def choose(self, paths, confirm_copy):
        """完整校验再更新选择。引用项目外资料时先由本人决定是否导入独立副本。"""
        from drawing.mcp.workspace import _safe

        selected = {}
        for path in paths:
            path = Path(path).absolute()
            suffix = path.suffix.lower()
            if suffix not in SOURCE or not _safe(path.name):
                raise ValueError("请选一张 CAD 图、图片或单页 PDF，材料清单可用 CSV 或 XLSX。")
            kind = "materials" if suffix in TABLE else "source"
            if kind in selected:
                raise ValueError("每次可选一张参考图和一份材料清单。多张参考图请分开处理。")
            item = Workspace(path.parent, allow_dwg=True).source(path.name, SOURCE)
            if item.stat().st_size > MAX_FILE:
                raise ValueError(f"{item.name} 超过 32 MiB，请分开或精简后再添加。")
            selected[kind] = item
        if not selected:
            return self
        primary = selected.get("source") or selected["materials"]
        root = Workspace(self.root or primary.parent).root
        outside = [p for p in selected.values() if p.parent != root]
        if outside and not confirm_copy(root, outside):
            return self
        updated = {"source": self.source, "materials": self.materials}
        for kind, item in selected.items():
            if item.parent != root:
                original = checksum(item)

                def copy(path, src=item, digest=original):
                    shutil.copyfile(_ordinary(src), path)
                    if checksum(path) != digest or checksum(_ordinary(src)) != digest:
                        raise ValueError("导入时文件发生了变化，请重新选择。")

                item = publish_copy(Workspace(root).root / item.name, copy)
            updated[kind] = item.name
        return Attachments(root, **updated)

    def verify(self, mode, *, allow_dwg):
        work = Workspace(self.root, allow_output=mode != "review", allow_dwg=allow_dwg, share_details=True)
        if self.source:
            if JOB.fullmatch(self.source):
                if self.materials:
                    raise ValueError("继续绘制时请移除材料清单。按用料试画时，请改选项目目录中的参考图。")
                from drawing.mcp.sketch import drawing_path

                drawing_path(work, self.source, edit_copy=mode != "review")
            else:
                work.source(self.source, DIAGRAMS)
        if self.materials:
            work.source(self.materials, TABLE)
        return work

    def title(self):
        if match := JOB.fullmatch(self.source):
            return match[1] + " · " + self.source[-8:]
        return self.source


@dataclass
class Turn:
    files: Attachments
    mode: str
    text: str
    prompt: str
    owner: str = ""
    result: dict = field(default_factory=dict)
    approved: bool = False
    preferences: bool = True
    outdated: bool = False

    def folder(self):
        name = self.result.get("job", {}).get("folder", "")
        return Workspace(self.files.root).job(name, JOB_FILES.keys())

    def file(self, *, proof=False):
        folder = self.folder()
        job = JOB.fullmatch(folder.name)[1]
        if proof and job != "局部试画":
            raise ValueError("请先选择要确认的局部试画。")
        return _ordinary(folder / (SAMPLE_PDF if proof else JOB_FILES[job]))

    def dwg(self):
        return _ordinary(
            Workspace(self.files.root).job(self.result["job"]["folder"], {"全屋出图"}) / DRAWING_DWG
        )

    def checks(self):
        from drawing.millwork.sample_preview import CHECKS

        return _ordinary(Workspace(self.files.root).job(self.result["job"]["folder"], {"全屋出图"}) / CHECKS)

    def checked_sample(self, *, current=False):
        """把界面中这轮资料与磁盘试画绑定。批准时服务层仍会独立验码并复核。"""
        from drawing.millwork.form import load_form
        from drawing.millwork.plan import plan_house
        from drawing.millwork.sources import check_inputs
        from drawing.millwork.workflow import _check_knowledge, sample_record, verify_sample_files

        work = Workspace(self.files.root, allow_dwg=self.files.source.lower().endswith(".dwg"))
        design, job, sample = (self.result[k] for k in ("design", "job", "sample"))
        folder = work.sample(job["folder"])
        # 大型需求书可能超过工具回包上限。此时从同一作业回读，仍逐项绑定原始摘要与校样。
        plan = plan_house(design.get("draft") or load_form(work.brief(folder.name)))
        plan.brief.require()
        receipt = sample_record(plan, folder)
        if not (
            sample["sample"] == folder.name
            and receipt.get("owner") == sample["owner"] == job["owner"]
            and receipt.get("brief_id") == sample["brief_id"] == job["brief_id"]
            and receipt.get("design_id") == sample["design_id"] == design["design_id"] == job["design_id"]
            and receipt.get("inputs") == design["inputs"]
            and receipt.get("knowledge_id", "") == design["knowledge_id"]
            and isinstance(receipt.get("files"), dict)
            and receipt["files"].get(SAMPLE_DXF) == sample["verification"]["sha256"]
        ):
            raise ValueError("这份试画与当前对话不符。请重新试画。")
        if current:
            check_inputs(design["inputs"], work.source)
            _check_knowledge(folder.parent, design["knowledge_id"], not self.preferences)
            verify_sample_files(plan, folder, receipt)
        return plan, folder

    def assembly(self):
        from drawing.millwork.sample_preview import load_sample

        plan, folder = self.checked_sample()
        view = load_sample(plan, folder)
        if (
            view.unit.key != self.result["job"]["owner"]
            or checksum(self.file()) != self.result["sample"]["verification"]["sha256"]
        ):
            raise ValueError("试画在回读期间有变化，请重新试画。")
        return view

    @property
    def can_approve(self):
        return (
            not self.approved
            and self.result.get("phase") == "待确认"
            and self.result.get("sample", {}).get("verification", {}).get("matches") is True
            and (self.result.get("opinion") or {}).get("decision", "reviewed") == "reviewed"
            and self.result.get("job", {}).get("folder", "").startswith("局部试画_")
        )


@dataclass
class Conversation:
    files: Attachments = field(default_factory=Attachments)
    turns: list[Turn] = field(default_factory=list)
    mode: str = "draw"
    draft: str = ""
    context: str = ""
    owner: str = ""
    owners: tuple[str, ...] = ()
    preferences: bool = True
    name: str = ""

    @property
    def title(self):
        if self.name:
            return self.name
        if self.turns:
            first = self.turns[0]
            name = first.files.title()
            words = " ".join(first.text.split())[:42]
            if name and first.mode in ("review", "complete"):
                return ("审查 · " if first.mode == "review" else "补全 · ") + name
            return words if words and words != "按图做" else name or words
        return (
            self.files.title()
            or self.files.materials
            or " ".join(self.draft.split())[:42]
            or (self.files.root.name if self.files.root else "新对话")
        )

    def change_files(self, files):
        previous = self.files
        if previous == files:
            return
        self.files = files
        # 追问时允许在原项目补上缺的图或用料。替换、移除或换项目时不跨资料沿用要求。
        if (
            previous.root != files.root
            or previous.source
            and previous.source != files.source
            or previous.materials
            and previous.materials != files.materials
        ):
            self.clear_context()

    def clear_context(self):
        self.context = self.owner = ""
        self.owners = ()

    def compose(self):
        text = self.draft.strip()
        if self.context:
            attached = self.turns and self.files != self.turns[-1].files and self.files.source
            return (self.context + "\n" + text).strip() if text or self.owner or attached else ""
        if text:
            return text
        if self.files.source:
            if self.mode == "complete":
                return "补齐可核对的矩形标注"
            if self.files.materials:
                return "按图做"
            if self.mode == "review":
                return "检查图纸"
        return ""

    def append(self, turn):
        self.turns.append(turn)
        self.draft = ""
        self.clear_context()
        if turn.result.get("phase") == "待补充" and (turn.mode == "draw" or turn.files.materials):
            self.context = turn.prompt
            check = turn.result.get("design", {}).get("check", {})
            if check.get("ready_for_sample") and len(check.get("components", [])) > 1:
                self.owners = tuple(row["id"] for row in check["components"])
        if len(self.turns) > 40:
            self.turns.pop(0)
