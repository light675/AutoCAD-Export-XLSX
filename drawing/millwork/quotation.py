# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从同一份成品生成内部报价。回读 DXF 取量，核验和 AI 只可增加待核项。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

from desktop_models import Project, Result
from drawing.pipeline import ExportFolder, Parsed, write
from quote_data import WOOD_GROUPS

from .archive import reopen_delivery
from .evidence import Review, validate_review
from .fields import INDEX
from .inspection import Audit, compare, read_formulas
from .plan import Plan, fmt
from .workflow import DRAWING_DWG, DRAWING_DXF, Job, _stamp

UNITS = ("平方", "米", "件")


@dataclass(frozen=True)
class Estimate:
    project: Project
    result: Result

    @property
    def path(self) -> Path:
        return Path(self.result.folder) / self.result.workbook


def groups(plan: Plan):
    return {u.key: INDEX[u.section].title for u in plan.units}


def _consistent(plan, q):
    return (
        q.get("两路一致") is True
        and q.get("一致") == len(plan.pieces)
        and q.get("DXF件数") == q.get("DWG件数") == plan.count
        and q.get("差异") == q.get("无法核验") == 0
    )


def verified(plan: Plan, job: Job, fresh: Audit | None = None) -> bool:
    """旧记录缺图面数据时可用同一对图纸的完整复测补齐，不消除任何已发现的差异。"""
    q = job.verification or {}
    if not _consistent(plan, q):
        return False
    delta = q.get("图面差异")
    if fresh:
        if not _consistent(plan, fresh.summary()):
            return False
        if delta is None and fresh.views and fresh.views.left_count and fresh.views.right_count:
            delta = len(fresh.views.changes)
    return type(delta) is int and delta == 0


def _rates(rates, names):
    if rates is None:
        return {}
    if not isinstance(rates, dict) or not set(rates) <= set(names) & set(WOOD_GROUPS):
        raise ValueError("请按本项目实际构件大类指定单价。")
    prices = {}
    for group, row in rates.items():
        if not isinstance(row, (tuple, list)) or len(row) != 2 or row[0] not in UNITS:
            raise ValueError(f"{group} 请选择平方、米或件，并附上单价或空值。")
        unit, value = row
        if value is not None and (
            type(value) not in (float, int)
            or not 0 <= value < 10**9
            or Decimal(str(value)).normalize().as_tuple().exponent < -4
        ):
            raise ValueError(f"{group} 的单价请填写非负数字，最多 9 位整数与 4 位小数。")
        prices[group] = (unit, value)
    return prices


def _review(job, feedback, measurement):
    if feedback is not None and measurement is not None:
        raise ValueError("复测记录与含实测的 AI 意见请二选一。")
    audit, review = feedback if feedback is not None else (measurement, None)
    if audit is None:
        return {}, None
    if audit.dxf_id != _stamp(job.folder / DRAWING_DXF) or audit.dwg_id != _stamp(job.folder / DRAWING_DWG):
        raise ValueError("复测与本次成品不属于同一对图纸。")
    if review is None:
        return {}, audit
    checked = validate_review(audit, review.audit_id, review.model, [asdict(n) for n in review.notes])
    return checked.by_code(), audit


def _tables(plan, job, reading, rates, feedback, measurement):
    from export_factory_csv import ExportTables, add_issue

    result = ExportTables()
    owner_groups = groups(plan)
    walls = plan.walls
    prices = _rates(rates, owner_groups.values())
    by_code = {p.code: p for p in reading.parts}
    notes, audit = _review(job, feedback, measurement)
    passed = verified(plan, job, audit) and (feedback is None or notes.keys() == by_code.keys())
    if not passed:
        add_issue(result.issues, "高-双路核验", "全部待核", "双路板件或图面核验不完整或有差异，请先回图。")
    if feedback is None:
        add_issue(result.issues, "提示-复核", "未带入 AI 意见", "本次使用程序核验结果。")
    if passed and job.verification.get("图面差异") is None:
        add_issue(
            result.issues,
            "提示-复核",
            "已补充图面核验",
            "旧出图记录未含图面核验，已通过相同版本的双路复测补齐。",
        )
    material_issues = plan.over_stock()
    for item in plan.brief.issues:
        stock = item.field in material_issues
        add_issue(
            result.issues,
            "中-材料尺寸" if stock else "提示-需求",
            "原板尺寸" if stock else "出图提示",
            item.message,
            obj=item.field,
        )

    for ref in plan.pieces:
        m = by_code[ref.code]
        group = owner_groups[ref.owner]
        unit, price = prices.get(group, ("平方", None))
        wall = walls[ref.wall]
        alerts = [] if passed else ["双路核验待确认"]
        if ref.code in material_issues:
            alerts.append("超出原板尺寸")
        if (note := notes.get(ref.code)) and note.conclusion != "一致":
            alerts.append("AI 建议复核")
            # 理由只进核查页，不能当作工艺指令、单价或排除标记。
            add_issue(
                result.issues, "中-AI意见", "AI 建议复核", note.conclusion, obj=ref.code, raw=note.reason
            )
        row = {
            "部件编号": m.code,
            "部件名称": f"{ref.owner} {m.name}",
            "长(mm)": fmt(m.length),
            "宽(mm)": fmt(m.width),
            "厚(mm)": fmt(m.thickness),
            "数量": str(m.quantity),
            "数量来源": "公式",
            "文字Handle": m.handles[0],
            "文字图层": "AX-PART",
            "图框ID": ref.owner,
            "构件大类": group,
            "材料": ref.material,
            "备注/工艺": " · ".join([wall["room"], ref.wall, ref.owner, ref.material, ref.grain]),
            "原始行": ref.formula,
            "识别来源": "全屋木作 DXF",
            "疑似待复核/提示": "，".join(alerts),
            "单位": unit,
        }
        if price is not None:
            row["_category_rate"] = price
        result.latest.append(row)
    return result


def quote_delivery(
    folder: Path,
    output: Path,
    *,
    rates=None,
    brief_id="",
    feedback: tuple[Audit, Review] | None = None,
    measurement: Audit | None = None,
    progress=lambda _: None,
) -> Estimate:
    """从原始成品新建内部报价。保留源目录和历史报价，未定价时仍可转入报价编辑器。"""
    from drawing.offers.pricing import Pricing

    progress("核对需求书、图纸和出图记录")
    folder = Path(folder)
    receipt = folder / "出图记录.json"
    start = _stamp(receipt)
    plan, job = reopen_delivery(folder)
    if brief_id and job.brief_id != brief_id:
        raise ValueError("成品与当前需求书版本不同，请重新打开成品。")
    p = plan.project
    project = Project(
        company=p.get("company", ""),
        customer=p.get("customer", ""),
        project=f"{p['title']}  {p['revision']}",
        note=f"{p['measurement']}尺寸，原板 {fmt(p['stock_length'])} × {fmt(p['stock_width'])} mm。"
        + ("生产前须复尺。" if p["measurement"] == "方案" else ""),
        save_csv=False,
    )
    project.validate()
    progress("重新读取 DXF 板件，核对构件和复核意见")
    source = folder / DRAWING_DXF
    reading = read_formulas(source)
    if not compare(plan.expected(), reading).matches:
        raise ValueError("DXF 下料公式与出图需求不一致，请重新核验。")
    tables = _tables(plan, job, reading, rates, feedback, measurement)
    stage = ExportFolder(Path(output))
    try:
        parsed = Parsed(source, tables, project, "", stage.path)
        result = write(parsed, parsed.check(progress), stage.path, progress)
        progress("回读报价台账，确认出图文件未变化")
        editor = Pricing.open(stage.path / result.workbook)
        if len(editor.data.rows) != len(plan.pieces):
            raise ValueError("内部报价行数与出图明细不符。")
        if reopen_delivery(folder)[1] != job or _stamp(receipt) != start:
            raise ValueError("转报价期间出图文件已变化，请重新打开成品。")
        stage.finish(result)
        return Estimate(project, result)
    finally:
        stage.close()
