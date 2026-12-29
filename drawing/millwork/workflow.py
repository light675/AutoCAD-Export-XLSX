# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""需求、局部试画、人工确认、完整出图与独立复核。所有交付均为新建目录。"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

from desktop_models import VERSION
from drawing.dwg import _fingerprint

from . import native
from .assembly_reference import design_check, require_design
from .books import Report, dxf_sample
from .cad import create_dxf
from .evidence import audit_id, checked_feedback
from .form import load_form, save_form, save_json
from .inspection import inspect_pair, read_formulas
from .plan import Plan, plan_house
from .proof import proof

SAMPLE_PDF = "试画校样.pdf"
SAMPLE_DXF = "局部试画.dxf"
SAMPLE_DWG = "局部试画.dwg"
DRAWING_DXF = "全屋木作.dxf"
DRAWING_DWG = "全屋木作.dwg"
BRIEF = "需求书.json"
RECEIPT = "试画记录.json"
GENERATOR = "wood-1.0"
SAMPLE_NAMES = {
    SAMPLE_PDF,
    SAMPLE_DXF,
    SAMPLE_DWG,
    BRIEF,
    "需求书.docx",
    "试画清单.xlsx",
    "01_DXF算法下料表.xlsx",
    "02_DWG实测.xlsx",
    "03_交叉核验.xlsx",
}


@dataclass(frozen=True)
class Job:
    folder: Path
    phase: str
    files: tuple[str, ...]
    owner: str
    brief_id: str
    count: int
    verification: dict | None = None
    report_id: str = ""

    def summary(self):
        return {**asdict(self), "folder": self.folder.name}


def _job(folder, phase, plan, owner="", audit=None):
    files = tuple(sorted(f.name for f in folder.iterdir()))
    report = next((f for f in files if f.startswith("03_交叉核验") and f.endswith(".xlsx")), "")
    return Job(
        folder,
        phase,
        files,
        owner,
        plan.brief.digest if plan else "",
        plan.count if plan else 0,
        audit.summary() if audit else None,
        _stamp(folder / report) if report else "",
    )


@contextmanager
def stage(output, label):
    """全部写完再改名发布。失败时只清理本次临时目录。"""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    dest = output / (label + "_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(4))
    with tempfile.TemporaryDirectory(dir=output, prefix=".wood-", ignore_cleanup_errors=True) as root:
        folder = Path(root) / "files"
        folder.mkdir()
        yield folder, dest
        if dest.exists():
            raise FileExistsError("出图目录已存在，请重新生成。")
        folder.rename(dest)


def _dump(file, data):
    with file.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def _plain(path):
    if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("试画文件不存在或为链接。请从原始试画目录重新选择。")
    return path


def _stamp(path):
    if _plain(path).stat().st_size > 256 * 1024 * 1024:
        raise ValueError("试画文件过大。")
    return _fingerprint(path).hex()


def _seal(payload, code):
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hmac.new(code.encode("ascii"), text.encode("utf-8"), hashlib.sha256).hexdigest()


def _record_sample(plan, folder, code, owner, origin="", *, design=None, review=None):
    hashes = {p.name: _stamp(p) for p in folder.iterdir()}
    if hashes.keys() - SAMPLE_NAMES:
        raise ValueError("出现意外试画文件，请重新试画。")
    payload = {
        "version": VERSION,
        "generator": GENERATOR,
        "origin": origin,
        "brief_id": plan.brief.digest,
        "owner": owner,
        "files": hashes,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "sample_id": secrets.token_hex(16),
    }
    if design is not None:
        if hashes[SAMPLE_DXF] != review["sha256"]:
            raise ValueError("复读后试画 DXF 已变化，请重新试画。")
        payload.update(design_id=design.design_id, inputs=design.inputs, dxf_review=review)
        if design.knowledge_id:
            payload.update(knowledge_id=design.knowledge_id, colors=plan.colors)
            if design.standards_only:
                payload["standards_only"] = True
    _dump(folder / RECEIPT, {**payload, "check": _seal(payload, code)})


def _reviewer(name):
    if not isinstance(name, str) or not re.fullmatch(
        r"[^\x00-\x1f\ud800-\udfff\ufffe\uffff]{1,64}", name.strip()
    ):
        raise ValueError("请填写实际核对试画的确认人。")
    return name.strip()


def _check_knowledge(output, knowledge_id, standards_only=False):
    from .knowledge import load_knowledge

    book = load_knowledge(output)
    if not knowledge_id:
        if book.for_design(False):
            raise ValueError("项目有已采用的规范，请载入设计知识重新预览并试画。")
        return
    current = book.for_design(not standards_only)
    if not current or current.digest != knowledge_id:
        raise ValueError("已采用的设计知识发生变化，请重新预览并试画。")


def sample_record(plan, folder):
    """读取当前版本记录，只有 _validated 会验证确认人和校样码。"""
    folder = Path(folder)
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("请选择原始试画目录。")
    file = _plain(folder / RECEIPT)
    if file.stat().st_size > 16384:
        raise ValueError("试画记录异常，请重新试画。")
    payload = json.loads(file.read_text(encoding="utf-8"))
    if (
        not isinstance(payload, dict)
        or payload.get("generator") != GENERATOR
        or payload.get("version") != VERSION
    ):
        raise ValueError("试画版本已变化，请重新试画。")
    if payload.get("brief_id") != plan.brief.digest:
        raise ValueError("需求书已经变化，请用当前尺寸重新试画。")
    return payload


def verify_sample_files(plan, folder, payload):
    files = payload.get("files")
    if (
        not isinstance(files, dict)
        or files.keys() - SAMPLE_NAMES
        or not {SAMPLE_PDF, SAMPLE_DXF, BRIEF, "需求书.docx"} <= files.keys()
        or not isinstance(payload.get("owner"), str)
        or payload.get("owner") not in {u.key for u in plan.units}
    ):
        raise ValueError("试画记录不完整，请重新试画。")
    for filename, digest in files.items():
        if _stamp(folder / filename) != digest:
            raise ValueError(f"试画文件 {filename} 已变化，原确认失效，请重新试画。")


def _validated(plan, folder, code, reviewer, confirmed, resolve_origin=None, resolve_input=None):
    if confirmed is not True:
        raise ValueError("请先由使用者核对并明确认可试画。")
    name = _reviewer(reviewer)
    code = re.sub(r"[ -]", "", code) if isinstance(code, str) else ""
    if not re.fullmatch("[0-9]{8}", code):
        raise ValueError("请使用校样末页的 8 位确认码。")
    folder = Path(folder)
    file = folder / RECEIPT
    payload = sample_record(plan, folder)
    check = payload.pop("check", None)
    if (
        not isinstance(check, str)
        or not re.fullmatch("[0-9a-f]{64}", check)
        or not hmac.compare_digest(_seal(payload, code), check)
    ):
        raise ValueError("确认码不匹配或试画记录被改动。请检查对应的试画校样。")
    origin = payload.get("origin", "")
    if origin:
        if not resolve_origin:
            raise ValueError("此试画关联原始需求书。请在生成它的工作区内继续或重新试画。")
        try:
            current = plan_house(load_form(resolve_origin(origin)))
        except (ValueError, OSError) as exc:
            raise ValueError("无法核对原始需求书。请恢复文件或重新试画。") from exc
        if not current.brief.ready or current.brief.digest != plan.brief.digest:
            raise ValueError("原始需求书在试画后发生变化，请按最新内容重新试画。")
    if "inputs" in payload:
        from .sources import check_inputs

        check_inputs(payload["inputs"], resolve_input)
        _check_knowledge(folder.parent, payload.get("knowledge_id", ""), payload.get("standards_only", False))
        if "knowledge_id" in payload:
            plan.colors = payload["colors"]
    verify_sample_files(plan, folder, payload)
    return {
        "reviewer": name,
        "sample_id": payload["sample_id"],
        "sample_owner": payload["owner"],
        "sample_created": payload["created"],
        "sample_hash": _stamp(file),
        "brief_id": plan.brief.digest,
        **({"design_id": payload["design_id"]} if "inputs" in payload else {}),
        **({"knowledge_id": payload["knowledge_id"]} if "knowledge_id" in payload else {}),
    }


def _forms(plan: Plan, root):
    save_json(plan.brief.data, root / BRIEF)
    doc = save_form(plan.brief.data, root / "需求书.docx")
    from .brief import read

    if read(load_form(doc)).digest != plan.brief.digest:
        raise ValueError("需求书回读与输入有差异，请检查保留词、空值和记录编号。")


def _make(plan: Plan, root: Path, progress, *, partial, with_dwg, reviewer=""):
    progress("生成毫米制视图、板件和尺寸标注")
    dxf = create_dxf(plan, root / (SAMPLE_DXF if partial else DRAWING_DXF), sample=partial)
    progress("用 DXF 下料解析器独立回读")
    left = read_formulas(dxf)
    require_design(plan, left)
    if not with_dwg:
        dxf_sample(root / "试画清单.xlsx", plan, left)
        return None
    progress("使用 AutoCAD 独立进程生成 DWG 副本")
    dwg = native.create_dwg(dxf, root / (SAMPLE_DWG if partial else DRAWING_DWG))
    progress("重新打开 DWG，测量轮廓、厚度与件数")
    audit = inspect_pair(dxf, dwg)
    if partial and not audit.matches:
        raise ValueError("试画的两路数据不一致。请核对 AutoCAD 版本、轮廓和文字。")
    if not design_check(plan, audit.formulas).matches:
        raise ValueError("生成过程中下料数据已变化，请检查出图目录。")
    progress("写入两路表格与交叉核验报告")
    Report(audit, plan, sample=partial, reviewer=reviewer).save(root)
    return audit


def _check_current(source_form, plan):
    """仅在当前会话核对用户直接导入的需求书，不把电脑路径写入试画记录。"""
    if source_form is None:
        return
    from .brief import read

    try:
        current = read(load_form(Path(source_form)))
    except (OSError, ValueError) as exc:
        raise ValueError("本次导入的需求书无法读取，请重新导入或重新保存表单。") from exc
    if not current.ready or current.digest != plan.brief.digest:
        raise ValueError("本次导入的需求书已更改，请导入最新版本再试画。")


def make_sample(
    payload, output, owner, *, with_dwg=None, origin="", source_form=None, progress=lambda _: None
) -> Job:
    progress("核对需求、墙面定位与三维干涉")
    plan = plan_house(payload)
    plan.brief.require()
    _check_current(source_form, plan)
    selection = plan.sample(owner)
    if with_dwg is None:
        with_dwg = native.ready()
    if type(with_dwg) is not bool:
        raise ValueError("请明确是否生成 DWG 试画。")
    return _write_sample(plan, selection, output, with_dwg, origin, source_form, progress)


def draw_design_sample(
    reference,
    materials,
    text,
    design_id,
    output,
    *,
    owner="",
    items=None,
    knowledge=None,
    resolve_input=None,
    progress=lambda _: None,
) -> Job:
    """按此次预览重新读取全部来源。入口可延迟创建输出目录，并在写入后再次检查授权文件。"""
    from .sources import check_inputs, preview_design_sources

    design = preview_design_sources(reference, materials, text, items=items, knowledge=knowledge)
    if design_id != design.design_id:
        raise ValueError("参考图、用料或要求与预览不符，请重新预览并核对。")
    plan = design.plan
    plan.brief.require()
    if not owner:
        if len(plan.units) != 1:
            raise ValueError("有多个可试画构件，请按预览中的编号选择一个。")
        owner = plan.units[0].key
    selection = plan.sample(owner)
    if resolve_input is None:
        paths = {p.name: p for p in (Path(reference), Path(materials))}

        def resolve_input(name, suffixes):
            return paths[name]

    check_inputs(design.inputs, resolve_input)
    output = output() if callable(output) else output
    _check_knowledge(output, design.knowledge_id, design.standards_only)
    return _write_sample(
        plan,
        selection,
        output,
        False,
        "",
        None,
        progress,
        design=design,
        resolve_input=resolve_input,
    )


def _write_sample(
    plan, selection, output, with_dwg, origin, source_form, progress, *, design=None, resolve_input=None
):
    owner = selection.units[0].key
    review = None
    with stage(output, "局部试画") as (folder, dest):
        _forms(plan, folder)
        audit = _make(selection, folder, progress, partial=True, with_dwg=with_dwg)
        if design is not None:
            from .sample_review import refine_staged_sample

            progress("审查试画，按方案补齐缺失的标注")
            initial = refine_staged_sample(selection, folder / SAMPLE_DXF)
        progress("生成校样，等待使用者核对")
        code = f"{secrets.randbelow(100000000):08d}"
        proof(selection, folder / SAMPLE_PDF, code=code[:4] + " " + code[4:])
        _check_current(source_form, plan)
        if design is not None:
            from .sample_review import review_sample_dxf
            from .sources import check_inputs

            progress("复读局部 DXF 的视图、标注、轮廓和柜体实体")
            review = review_sample_dxf(selection, folder / SAMPLE_DXF)
            review.update(initial)
            if not initial["restored_dimensions"] and initial["first_sha256"] != review["sha256"]:
                raise ValueError("试画在审查后发生变化，请重新生成。")
            check_inputs(design.inputs, resolve_input)
            _check_knowledge(output, design.knowledge_id, design.standards_only)
        _record_sample(plan, folder, code, owner, origin, design=design, review=review)
    job = _job(dest, "待确认", selection, owner, audit)
    return replace(job, verification=review) if review else job


def recheck_design_sample(reference, materials, text, design_id, folder, *, knowledge=None, items=None):
    """重新读资料和校样，不读取 PDF 内容、不代替人工验码。"""
    from .inspection import _load_dxf, read_dxf_contours
    from .sample_review import review_sample_dxf
    from .sources import preview_design_sources

    design = preview_design_sources(reference, materials, text, knowledge=knowledge, items=items)
    if design.design_id != design_id:
        raise ValueError("本次资料和预览不同，请重新预览。")
    plan = design.plan
    plan.brief.require()
    folder = Path(folder)
    receipt = sample_record(plan, folder)
    if (receipt.get("design_id") != design_id or receipt.get("inputs") != design.inputs
            or receipt.get("knowledge_id", "") != design.knowledge_id):
        raise ValueError("试画与资料版本不一致。")
    verify_sample_files(plan, folder, receipt)
    scope = plan.sample(receipt["owner"])
    dxf = folder / SAMPLE_DXF
    review = review_sample_dxf(scope, dxf)
    if review["sha256"] != receipt["files"][SAMPLE_DXF]:
        raise ValueError("试画的图纸已变化。")
    formulas, doc = _load_dxf(dxf)
    measured = read_dxf_contours(doc)
    by_code = {p.code: p for p in measured.parts}
    rows = [
        {"code": part.code, "name": part.name, "formula_mm": part.size, "quantity": part.quantity,
         "measured_mm": by_code[part.code].size, "measured_count": by_code[part.code].quantity}
        for part in formulas.parts
    ]
    verify_sample_files(plan, folder, receipt)
    _check_knowledge(folder.parent, design.knowledge_id, design.standards_only)
    for role, file in (("reference", reference), ("materials", materials)):
        if design.inputs[role]["sha256"] != _stamp(Path(file)):
            raise ValueError("复核过程中输入资料已变化。")
    return {"sample": folder.name, "owner": receipt["owner"], "design_id": design_id,
            "brief_id": plan.brief.digest, "verification": review, "parts": rows,
            "phase": "待确认", "action": "请本人查看校样。此次复核不含整套图、DWG 或人工验码。"}


def deliver(
    payload,
    output,
    sample_dir,
    *,
    code,
    reviewer,
    confirmed=False,
    resolve_origin=None,
    resolve_input=None,
    source_form=None,
    progress=lambda _: None,
) -> Job:
    progress("验证试画、确认信息与本次需求")
    plan = plan_house(payload)
    plan.brief.require()
    _check_current(source_form, plan)
    approval = _validated(plan, sample_dir, code, reviewer, confirmed, resolve_origin, resolve_input)
    if not native.ready():
        raise ValueError("整套 DWG 出图和独立测量需要本机已授权的 AutoCAD Core Console。试画文件仍保留。")
    with stage(output, "全屋出图") as (folder, dest):
        _forms(plan, folder)
        audit = _make(plan, folder, progress, partial=False, with_dwg=True, reviewer=approval["reviewer"])
        progress("生成分墙校对图与三维柜体检查报告")
        proof(plan, folder / "全屋校对图.pdf")
        from drawing.cabinet.exchange import write_model
        from drawing.cabinet.report import export_workbook

        for u in plan.units:
            if u.structure:
                # 固定前缀使 CON、LPT1 等编号也能在 Windows 上使用。
                base = folder / "三维柜体" / ("柜体_" + u.key)
                write_model(u.structure.assembly, base.with_suffix(".json"))
                export_workbook(u.structure, base.with_suffix(".xlsx"))
        _check_current(source_form, plan)
        if approval != _validated(plan, sample_dir, code, reviewer, confirmed, resolve_origin, resolve_input):
            raise ValueError("试画文件在生成期间发生变化，请重新核对。")
        phase = "双路一致，待 AI 复核" if audit.matches else "双路异常，需人工核对"
        _dump(
            folder / "出图记录.json",
            {
                **approval,
                "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                "phase": phase,
                "summary": audit.summary(),
                "audit_id": audit_id(audit),
                "dxf_id": audit.dxf_id,
                "dwg_id": audit.dwg_id,
                "files": {
                    p.relative_to(folder).as_posix(): _fingerprint(p).hex()
                    for p in folder.rglob("*")
                    if p.is_file()
                },
            },
        )
    return _job(dest, phase, plan, audit=audit)


def _context(folder, audit):
    """仅当成品记录、图纸和需求指纹仍一致时才附上原项目资料。"""
    folder = Path(folder)
    try:
        receipt = _plain(folder / "出图记录.json")
        brief = _plain(folder / BRIEF)
        if folder.is_symlink() or folder.is_junction() or receipt.stat().st_size > 196608:
            return None
        if any(p.stat().st_nlink != 1 for p in (receipt, brief)):
            return None
        record = json.loads(receipt.read_text(encoding="utf-8"))
        if (
            not isinstance(record, dict)
            or record.get("dxf_id") != audit.dxf_id
            or record.get("dwg_id") != audit.dwg_id
            or not isinstance(record.get("files"), dict)
            or record["files"].get(BRIEF) != _stamp(brief)
        ):
            return None
        plan = plan_house(load_form(brief))
        if not plan.brief.ready or record.get("brief_id") != plan.brief.digest:
            return None
        if not design_check(plan, audit.formulas).matches:
            return None
        return plan, _reviewer(record["reviewer"]) if "reviewer" in record else ""
    except (OSError, ValueError, RecursionError):
        return None


def review_pair(dxf, dwg, output, *, review=None, include_project=False):
    """可对人工另存后的一对文件重新核验，错误和差异仍作为真实输出保留。"""
    job, _ = measure_and_save(dxf, dwg, output, review=review, include_project=include_project)
    return job


def measure_and_save(dxf, dwg, output, *, review=None, include_project=False):
    """保留与新表完全同一轮的实测，用于本次会话的报价核验。"""
    audit = inspect_pair(Path(dxf), Path(dwg))
    opinion = checked_feedback(audit, review) if review is not None else None
    plan, reviewer = None, ""
    dxf, dwg = Path(dxf), Path(dwg)
    if include_project and dxf.parent == dwg.parent and (dxf.name, dwg.name) == (DRAWING_DXF, DRAWING_DWG):
        plan, reviewer = _context(dxf.parent, audit) or (None, "")
    with stage(output, "成品复核") as (folder, dest):
        Report(audit, plan=plan, review=opinion, reviewer=reviewer).save(folder)
        if opinion:
            _dump(folder / "AI复核意见.json", opinion.payload())
        if (audit.dxf_id, audit.dwg_id) != tuple(_fingerprint(p).hex() for p in (dxf, dwg)):
            raise ValueError("保存时图纸发生变化，请使用最新版本重新测量。")
    job = _job(dest, "已记录 AI 意见" if opinion else "已重新测量", plan, audit=audit)
    if opinion:
        job.verification.update(opinion.summary(audit))
    return job, audit
