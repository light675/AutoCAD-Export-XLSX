# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用自生成文件检验便携程序的依赖、读写及界面。仅在明确指定 --feature-test 时执行。"""

from __future__ import annotations

import json
import tempfile
import traceback
from pathlib import Path

from desktop_models import Project

from . import examples


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def studio_test(window, app):
    """从整包里的真实窗口发起任务，防止只在源码环境中能导入 MCP 或绘图组件。"""
    import time

    from PySide6.QtCore import QEventLoop, QTimer

    from .files import checksum
    from .ui.studio_dialogs import Approval
    from .ui.studio_knowledge import Library
    from .ui.studio_result import Gallery

    studio = window.studio
    composer = studio.composer
    require(len(window.nav) == 2 and window.pages.currentWidget() is studio, "双入口或首页不符")
    require(studio.config is None, "自检必须离线")
    window.nav[1].click()
    require(window.pages.currentIndex() == 0, "无法切到 DXF 导出")
    window.nav[0].click()
    studio.welcome.demo.click()
    files = studio.chat.files
    require(files.root and files.materials and files.source, "无法创建独立玄关练习。" + studio.notice.text())
    source, bom = files.root / files.source, files.root / files.materials
    before = [checksum(source), checksum(bom)]
    modes = []

    def send():
        n = len(studio.chat.turns)
        require(composer.send.isEnabled(), "发送按钮不可用")
        composer.send.click()
        deadline = time.monotonic() + 75
        while studio.busy and time.monotonic() < deadline:
            loop = QEventLoop()
            QTimer.singleShot(25, loop.quit)
            loop.exec()
        if studio.busy:
            studio.worker.requestInterruption()
            studio.worker.wait()
            app.processEvents()
            raise RuntimeError("对话任务超时")
        app.processEvents()
        require(len(studio.chat.turns) == n + 1, "对话未返回结果。" + studio.notice.text())
        turn = studio.chat.turns[-1]
        require(not turn.result.get("model") and turn.result["events"][0] == "cad_status", "非离线 MCP")
        modes.append(turn.mode)
        return turn

    trial = send()
    require(trial.can_approve and trial.file(proof=True).is_file(), "试画没有停在人工确认")
    require(studio.cards[-1].view.height() >= 160, "预览图面被压缩")
    trial.checked_sample(current=True)
    sample = trial.assembly()
    gallery = Gallery(studio, trial.result, show_plan=True)
    proof = Approval(studio, trial)
    library = Library(studio, files.root)
    try:
        require(not proof.submit.isEnabled() and not trial.approved, "未填写确认信息却允许整套出图")
        require(not library.book.history, "练习混入已有项目数据")
        require(len(sample.boards) == 4 and sample.measured, "局部板件数异常")
        require(gallery.cabinet and len(gallery.cabinet.canvas.panels) == 14, "整柜方案不符")
    finally:
        for dialog in (gallery, proof, library):
            dialog.close()
            dialog.deleteLater()
    studio.new.click()
    composer.modes["review"].click()
    require(studio.attach([source]), "未能添加练习文件")
    review = send()
    require(review.result["phase"] == "已审查" and "job" not in review.result, "只读审查异常")
    studio.follow_sketch(review, "complete")
    copy = send()
    require(
        copy.file().is_file() and copy.file() != source and not copy.result["review"]["additions"]
        and copy.result["events"].count("review_drawing") == 2,
        "另存补标与复审异常",
    )
    require(before == [checksum(source), checksum(bom)], "练习原件有变化")
    return {
        "studio_modes": modes,
        "studio_proof_pieces": len(sample.boards),
        "studio_design_pieces": trial.result["design"]["check"]["total_pieces"],
        "studio_added_dimensions": copy.result["review"]["dimensions"] - review.result["review"]["dimensions"],
        "studio_originals_unchanged": True,
    }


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


def scanner_test(samples, root, window):
    """验证原稿到工作台的连接。自检绝不弹出设备窗口或操作进纸器。"""
    import sys

    from .scans.acquire import _windows, store
    from .scans.stack import merge_images
    from .ui.scanner import ScannerDialog

    dialog = ScannerDialog(window, root)
    source = samples / examples.IMAGE
    received = False
    if sys.platform == "win32":
        try:
            with _windows() as dispatch:
                image = dispatch("WIA.ImageFile")
                image.LoadFile(str(source))
                shot = store(image, dialog.folder)
                image = None
        except ValueError as exc:
            if "0x80040154" not in str(exc) and "系统未注册" not in str(exc):
                raise
        else:
            require(shot.pages == 1 and shot.path.read_bytes() == source.read_bytes(), "采集原稿回读失败")
            dialog.add(source, "样例")
            dialog.add(shot.path, "原稿")
            require(dialog.bundle.isEnabled(), "无法合并扫描件")
            combined = merge_images(dialog.paths, dialog.folder)
            require(combined.exists(), "未保存多页原稿")
            received = True
    dialog.close()
    dialog.deleteLater()
    return {"wia_image_roundtrip": received}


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
    first, second = samples / examples.CATALOG_OLD, samples / examples.CATALOG_NEW
    catalog = compare_documents(first, second)
    require(
        catalog.is_catalog and catalog.counts == {"变更": 3, "一致": 2, "新增": 1, "减少": 1},
        "目录对照条数不符",
    )
    page.drop_files([first, second])
    page.loaded(catalog)
    page.search.setText("白橡饰面")
    app.processEvents()
    require(
        len(page.grid.order) == 1
        and "12mm" in page.left.toPlainText()
        and "15mm" in page.right.toPlainText(),
        "目录差异定位失败",
    )
    export_comparison(catalog, root / "目录对照.xlsx")
    return {"differences": len(diff.changed), "catalog_changes": len(catalog.changed)}


def millwork_test(samples, root, window, app):
    from .millwork.books import Report, _book, _mark
    from .millwork.form import load_form
    from .millwork.inspection import compare, read_formulas
    from .millwork.interview import local_notes
    from .millwork.paired_solids import compare_solids
    from .millwork.plan import plan_house
    from .millwork.results import read_checks
    from .millwork.stock import StockOptions, simulate
    from .millwork.stock_books import write_book
    from .millwork.stock_pdf import preview_layout
    from .millwork.workflow import SAMPLE_DXF, SAMPLE_PDF, make_sample
    from .ui.check_book import CheckDialog
    from .ui.interview import Interview
    from .ui.mcp_setup import Connection
    from .ui.paired_solids import SolidDialog
    from .ui.sample_view import SampleDialog
    from .ui.stock_dialog import StockDialog
    from .ui.wood_questions import QuestionsDialog
    from .ui.wood_quote import EstimateDialog

    # 便携包自检不需要 AutoCAD、网络或客户图纸，也不代替操作者确认试画。
    window.show_page(7)
    page = window.wood
    payload = load_form(samples / examples.WOOD)
    job = make_sample(payload, root, "C01", with_dwg=False)
    require((job.folder / SAMPLE_PDF).is_file() and job.phase == "待确认", "缺少试画校样")
    read = read_formulas(job.folder / SAMPLE_DXF)
    require(not read.errors and read.model and len(read.model.solids) == 16, "三维试画回读错误")
    page.restore(job.folder)
    app.processEvents()
    require(page.stack.currentIndex() == 2 and not page.next.isEnabled(), "试画未停在确认页")
    sample = SampleDialog(page, page.sample_view)
    try:
        sample.angle.setValue(42)
        require(
            sample.list.count() == 16 and sample.canvas.swing == 42 and bool(sample.canvas.moving_door),
            "试画开门或板件定位异常",
        )
        require(not page.next.isEnabled() and not page.accept.isChecked(), "三维预览不能代替人工确认")
    finally:
        sample.close()
    notes = local_notes((samples / examples.NOTES).read_text(encoding="utf-8-sig"))
    require(plan_house(notes.draft()).brief.ready, "离线沟通整理缺少字段")
    draft = Interview(page, page.model_config)
    draft.present(notes)
    require(draft.apply.isEnabled(), "沟通记录不能带入表单")
    draft.close()
    questions = QuestionsDialog(page, plan_house({}).brief, {})
    questions.use_format()
    require(
        "待填写" in questions.reply.toPlainText() and not questions.use.isEnabled(),
        "缺项追问未填写时不应继续",
    )
    questions.close()
    connection = Connection(page, root)
    require("--workspace" in connection.code.toPlainText(), "MCP 配置缺少工作区")
    connection.close()
    # 临时自检夹具用同一试画的两份记录，单测回读与对照界面，不代表 DWG 实测。
    with tempfile.TemporaryDirectory(dir=root) as folder:
        report = Report(compare(read, read), sample=True)
        workbook = _book()
        report.comparison(workbook)
        for side in (False, True):
            report.assembly(workbook, read, dwg=side)
        file = Path(folder) / "自检夹具.xlsx"
        _mark(workbook, file)
        book = read_checks(file)
        compare_ui = CheckDialog(page, book)
        parts = compare_solids(book)
        require(len(parts) == 16 and not any(p.differences for p in parts), "三维对照数据不符")
        viewer = SolidDialog(compare_ui, parts)
        require(viewer.pick.count() == 16 and not viewer.only.isEnabled(), "装配对照界面数据不符")
        viewer.close()
        compare_ui.close()
    # 仅检查计价弹窗可加载，不构造确认，也不对局部试画生成报价。
    page.product = job
    dialog = EstimateDialog(page)
    require(set(dialog.inputs) == {"护墙板", "门套", "柜体"}, "全屋报价单位缺失")
    dialog.close()
    # 在内部虚构需求上测试计算与输出。只在临时目录验证，界面仍停在试画阶段。
    demo_stock = StockDialog(page)
    require(not demo_stock.export.isEnabled(), "未试排时不应允许输出")
    demo_stock.close()
    trial = simulate(page.plan, StockOptions(3.2, 5, True, True))
    require(trial.placed == 56 and len(trial.held) == 1 and len(trial.sheets) <= 15, "试算明细或原板张数异常")
    write_book(trial, root / "试排检查.xlsx")
    require(preview_layout(trial).startswith(b"%PDF"), "试排图生成失败")
    page.product = None
    return {
        "stock_sheets": len(trial.sheets),
        "stock_pending": len(trial.held),
        "proof_panels": job.count,
        "brief_fields": len(notes.facts),
        "full_delivery_approved": False,
    }


def correction_test(samples, root, window):
    from .correction.index import file_hash
    from .correction.plan import STYLE, create
    from .correction.write import store_copy

    original = samples / examples.CORRECTION
    before = file_hash(original)
    plan = create(original)
    window.show_page(8)
    page = window.correction
    require(not page.ai.isEnabled(), "未选图纸时不应启用模型")
    page.assign(original)
    page.loaded(plan)
    page.choose_styles()
    try:
        edits = {e.key: e.proposal for e in plan.edits if e.kind == STYLE}
        require(len(edits) == len(page.selected) == 4, "分隔符勾选异常")
        copy = store_copy(plan, edits, root)
        require(file_hash(original) == before and file_hash(copy) != before, "原图或校订副本验证失败")
        require(STYLE not in create(copy).summary(), "副本未规范分隔符")
        return {"corrected_texts": len(edits), "source_unchanged": True}
    finally:
        page.dirty = False


def manual_test(window, app):
    import sys

    from PySide6.QtCore import Qt

    from .ui.manual import Manual

    folder = (
        Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    )
    view = Manual(window, folder)
    view.setAttribute(Qt.WA_DontShowOnScreen)
    try:
        view.show()
        app.processEvents()
        require(all(d.characterCount() > 700 for d in view.documents), "打包时遗漏了指南")
        view.query.setText("submit_dwg_review")
        view.search()
        require(view.chapters.currentIndex() == 3 and view.hits, "手册全文检索失败")
        return len(view.documents)
    finally:
        view.close()
        view.deleteLater()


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
        report = studio_test(window, app)
        samples = examples.create_examples(root)
        report.update(scan_test(samples, root))
        report.update(scanner_test(samples, root, window))
        report.update(locator_test(samples, root, window, app))
        report.update(names_test(samples, root, window))
        report.update(compare_test(samples, root, window, app))
        app.processEvents()
        report.update(cabinet_test(samples, root, window))
        report.update(trial_and_pricing_test(samples, root, window, app))
        app.processEvents()
        report.update(millwork_test(samples, root, window, app))
        report.update(correction_test(samples, root, window))
        report["manual_chapters"] = manual_test(window, app)
        report["routes"] = len(specification()["paths"])
        (root / "features.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        return 0
    except Exception:
        (root / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        return 1
    finally:
        if window:
            window.close()
