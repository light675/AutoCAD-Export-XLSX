# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用自生成文件检验便携程序的依赖、读写及界面。仅在明确指定 --feature-test 时执行。"""

from __future__ import annotations

import json
import traceback
from pathlib import Path

from desktop_models import Project

from . import examples


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def scan_test(samples, root):
    from .pipeline import export_to_stage
    from .scans.review import Review

    stage = root / "ocr"
    stage.mkdir()
    result = export_to_stage(samples / examples.PDF, stage, Project())
    review = Review.open(stage)
    n = result.counts["total"]
    require(len(review.pages) == 2 and all(review.image(i).is_file() for i in (1, 2)), "扫描页不完整")
    require(n == 10 and n == result.counts["pending"] == len(review.items), "扫描行数或待核状态异常")
    rows = [{**row, "处理": "待核"} for row in review.items]
    rows[0].update({"处理": "计入", "部件编号": "G01", "部件名称": "左侧板"})
    corrected = review.export(root / "对照复核.xlsx", rows, Project(), examples.PDF)
    require(corrected.is_file(), "复核版工作簿未生成")
    return {"ocr_pages": len(review.pages), "ocr_pending": n, "ocr_items": result.counts["ocr_cells"]}


def names_test(samples, root, window):
    from openpyxl import load_workbook

    from .naming.report import write_review
    from .naming.save import write_names
    from .naming.suggest import plan_names

    plan = plan_names(samples / examples.TARGET, samples / examples.REFERENCE)
    window.show_page(4)
    page = window.naming
    page.loaded(plan)
    page.confirm.click()
    changes = page.model.changes()
    require(changes.get("S1R2") == "左侧板" and "S1R7" not in changes, "补名证据处理异常")
    write_review(plan, root / "补名复核.xlsx", changes)
    target = write_names(plan.source, changes, root / "核对名称.xlsx")
    book = load_workbook(target, read_only=True)
    try:
        ws = book.active
        require(ws["C2"].value == "左侧板" and not ws["C7"].value, "未采用的单元格发生变化")
        require(ws["J2"].value == "=D2*E2*G2/1000000", "原有公式发生变化")
    finally:
        book.close()
    return {"names": len(changes), "ambiguous": len(plan.alternatives)}


def locator_test(samples, root, window, app):
    from PySide6.QtCore import Qt

    from .pipeline import export_to_stage
    from .ui.locator import Locator

    stage = root / "locator"
    stage.mkdir()
    project = Project(prices={"平方": 187.30})
    result = export_to_stage(samples / examples.DEMO_NAME, stage, project, with_locator=True)
    require(result.locator and len(result.sources) == 8, "缺少定位索引")
    window.results.set_results([("练习", result)])
    window.show_page(1)
    window.results.data.click()
    window.results.search.setText("B03")
    require(len(window.results.model.order) == 2, "未找到两个同编号候选")
    dialog = Locator(window, result.locator, window.results.source_row())
    try:
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.show()
        app.processEvents()
        require(
            dialog.canvas.selected is not None and dialog.frame_btn.isEnabled(), "过滤后的明细丢失图框或标注"
        )
        require(dialog.sheet.marks[dialog.canvas.selected].codes == ["B03"], "定位到了其他编号")
        dialog.show_frame()
        require(not dialog.canvas.grab().isNull(), "简图渲染失败")
        from .offers.pdf import save_pdf
        from .offers.reader import read_offer
        from .offers.workbook import export_excel

        snapshot = read_offer(stage / result.workbook)
        require(snapshot.pending == 5 and snapshot.offer.products == 3, "客户单计入范围不正确")
        require(
            int(snapshot.offer.total * 100) == result.counts["subtotal_cents"], "客户单金额与原报价不一致"
        )
        window.show_page(5)
        window.offers.loaded(snapshot)
        app.processEvents()
        pdf = window.offers.preview.payload
        require(pdf and window.offers.preview.page.maximum() == 1, "客户报价 PDF 预览不可用")
        save_pdf(pdf, root / "客户报价.pdf")
        export_excel(snapshot.offer, root / "客户报价.xlsx")
        return {
            "located": len(result.sources),
            "marks": len(dialog.sheet.marks),
            "customer_products": snapshot.offer.products,
            "customer_pdf_bytes": len(pdf),
        }
    finally:
        dialog.close()


def cabinet_test(samples, root, window):
    from .cabinet.checks import check_assembly
    from .cabinet.exchange import read_model
    from .cabinet.report import export_workbook

    normal = check_assembly(read_model(samples / examples.NORMAL))
    require(not normal.findings and len(normal.assembly.panels) == 16, "坐标样例读取异常")
    window.show_page(3)
    window.cabinet.imported(read_model(samples / examples.ERRORS))
    report = window.cabinet.report
    rules = {issue.rule for issue in report.findings}
    require({"板件干涉", "开门干涉", "疑似悬空"} <= rules, "几何检查未识别预设的问题")
    model = read_model(samples / examples.SOLIDS)
    require(len(model.panels) == 16, "三维 DXF 解析异常")
    book = export_workbook(report, root / "柜体检查.xlsx")
    require(len(read_model(book).panels) == 16, "未能从检查报告还原板件")
    return {"solids": len(model.panels), "alerts": len(report.findings)}


def trial_and_pricing_test(samples, root, window, app):
    from PySide6.QtCore import Qt

    from .cabinet.cuts import Case
    from .offers.pricing import Pricing
    from .offers.reader import read_offer
    from .offers.save_pricing import save_pricing
    from .pipeline import export_to_stage
    from .ui.price_dialog import PricingDialog
    from .ui.trial_dialog import TrialDialog

    stage = root / "试拼"
    stage.mkdir()
    result = export_to_stage(samples / examples.TRIAL, stage, Project())
    cases = [Case.restore(case) for case in result.fit_cases]
    require(len(cases) == 2, "切料试拼候选异常")
    dialog = TrialDialog(window.cabinet, cases)
    dialog.setAttribute(Qt.WA_DontShowOnScreen)
    dialog.show()
    dialog.forward.click()
    app.processEvents()
    try:
        require(not dialog.use.isEnabled() and bool(dialog.marks), "试拼确认或板件标记缺失")
        dialog.agree.click()
        require(dialog.use.isEnabled() and len(dialog.output.panels) == 8, "试拼板件数不符")
    finally:
        dialog.close()
    session = Pricing.open(stage / result.workbook)
    ui = PricingDialog(window, session)
    ui.setAttribute(Qt.WA_DontShowOnScreen)
    ui.show()
    try:
        ui.price.setText("185.50")
        ui.batch()
        require(ui.next_step.isEnabled(), "分类填价后不能预览")
        saved = save_pricing(session, root / "核价副本.xlsx")
        require(read_offer(saved).offer == session.preview().offer, "核价副本与预览金额不一致")
    finally:
        while session.history:
            session.undo()
        ui.close()
    return {"trial_groups": len(cases), "priced_rows": len(session.data.rows)}


def compare_test(samples, root, window, app):
    from .revisions.match import compare_documents
    from .revisions.report import export_comparison

    before, after = samples / examples.OLD, samples / examples.NEW
    diff = compare_documents(before, after)
    require(diff.counts == {"变更": 2, "新增": 1, "减少": 1, "一致": 2}, "版本对照行数不符")
    window.show_page(6)
    page = window.comparison
    page.drop_files([before, after])
    page.loaded(diff)
    page.scope.setCurrentIndex(3)
    page.search.setText("活动层板")
    app.processEvents()
    require(
        len(page.grid.order) == 1 and "764" in page.left.toPlainText() and "758" in page.right.toPlainText(),
        "未能对照尺寸修改",
    )
    export_comparison(diff, root / "版本对照表.xlsx")
    return {"differences": len(diff.changed)}


def run(app, owner, folder):
    from PySide6.QtCore import Qt

    from .api.spec import specification

    root = Path(folder).absolute()
    try:
        root.mkdir(parents=True, exist_ok=False)
    except OSError:
        return 2
    window = None
    try:
        window = owner(root / "输出", root / "company.json", load_company=False)
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.show()
        samples = examples.create_examples(root)
        report = scan_test(samples, root)
        report.update(locator_test(samples, root, window, app))
        report.update(names_test(samples, root, window))
        report.update(compare_test(samples, root, window, app))
        app.processEvents()
        report.update(cabinet_test(samples, root, window))
        report.update(trial_and_pricing_test(samples, root, window, app))
        app.processEvents()
        report["routes"] = len(specification()["paths"])
        (root / "features.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return 0
    except Exception:
        (root / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        return 1
    finally:
        if window:
            window.close()
