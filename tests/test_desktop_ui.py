# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可选 Qt 集成测试，验证交互、进程取消、错误隔离和资料保存。"""

import os
import sys
import time
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@unittest.skipUnless(find_spec("PySide6"), "桌面版测试需要安装 requirements-desktop.txt")
class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from desktop_app import QApplication, make_app

        cls.app = QApplication.instance() or make_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from desktop_app import Qt, Window

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "输出文件"
        self.profile = self.root / "profile" / "company.json"
        self.w = Window(self.output, self.profile)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.resize(920, 640)
        self.w.show()
        self.app.processEvents()
        self.addCleanup(self.w.close)
        self.addCleanup(self.w.jobs.cancel)

    def wait_until_done(self):
        from PySide6.QtTest import QTest

        deadline = time.monotonic() + 65
        while self.w.jobs.active and time.monotonic() < deadline:
            QTest.qWait(30)
        self.assertFalse(self.w.jobs.active, "子进程未如期结束")
        self.app.processEvents()
        self.assertFalse(list(self.output.glob(".cad-work-*")))

    def test_wood_editing_clears_proof_and_confirmation(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import QMessageBox

        from drawing.millwork.fields import example
        from drawing.millwork.plan import plan_house

        self.w.show_page(7)
        page = self.w.wood
        self.addCleanup(setattr, page, "dirty", False)
        self.assertFalse(page.steps[2].isEnabled())
        page.demo.click()
        page.plan = plan_house(example())
        self.assertTrue(page.plan.brief.ready)
        # 只验证界面状态，不触发真实出图。
        page.sample_dir = self.root
        page.jump(2)
        self.assertFalse(page.next.isEnabled())
        page.accept.setChecked(True)
        page.reviewer.setText("样板测试")
        self.assertFalse(page.next.isEnabled())
        page.code.setText("12345678")
        self.assertTrue(page.next.isEnabled())
        page.jump(0)
        page.editor.tabs["cabinets"].click()
        page.editor.copy.click()
        self.assertFalse(page.editor.record().get("id"))
        self.assertIsNone(page.plan)
        self.assertIsNone(page.sample_dir)
        self.assertFalse(page.steps[2].isEnabled())
        self.assertEqual(page.code.text(), "")
        self.assertFalse(page.accept.isChecked())
        self.assertTrue(page.dirty)
        self.assertEqual(len(page.editor.payload()["cabinets"]), 3)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            page.editor.remove.click()
        self.assertEqual(len(page.editor.payload()["cabinets"]), 3)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            page.editor.remove.click()
        self.assertEqual(len(page.editor.payload()["cabinets"]), 2)
        self.assertTrue(plan_house(page.editor.payload()).brief.ready)

    def test_trial_can_rotate_without_approving_and_cannot_follow_a_new_selection(self):
        from unittest.mock import patch

        from drawing.millwork.fields import example
        from drawing.millwork.plan import plan_house
        from drawing.millwork.sample_preview import load_sample
        from drawing.millwork.workflow import make_sample
        from drawing.ui.sample_view import SampleDialog
        from drawing.ui.save_job import SaveJob

        self.w.show_page(7)
        page = self.w.wood
        data = example()
        plan = plan_house(data)
        page.display_plan(plan)
        sample = make_sample(data, self.root, "C01", with_dwg=False)
        view = load_sample(plan, sample.folder)
        with patch.object(SaveJob, "run", return_value=view):
            page.show_sample(sample.folder)
        self.assertTrue(page.look.isVisible())
        self.assertTrue(page.sample_sheet.isHidden())
        self.assertEqual(page.component.currentData(), "C01")
        dialog = SampleDialog(page, view)
        dialog.angle.setValue(70)
        self.assertEqual(dialog.canvas.swing, 70)
        self.assertIsNotNone(dialog.canvas.moving_door)
        self.assertEqual(len({dialog.list.item(i).text() for i in range(dialog.list.count())}), 16)
        dialog.choose(next(b.panel.code for b in view.boards if b.piece.code == "G0009"))
        self.assertFalse(dialog.warning.isHidden())
        self.assertIsNone(dialog.canvas.moving_door)
        dialog.spread.setValue(25)
        self.assertEqual(dialog.canvas.spread, 0.25)
        dialog.home()
        self.assertEqual(dialog.canvas.swing, 0)
        dialog.close()
        self.assertFalse(page.accept.isChecked())
        self.assertFalse(page.next.isEnabled())
        page.jump(1)
        page.component.setCurrentIndex(page.component.findData("T01"))
        self.assertFalse(page.steps[2].isEnabled())
        self.assertIsNone(page.sample_view)
        self.assertIsNone(page.sample_dir)

    def test_feedback_drop_and_find_require_matching_delivery_then_preview(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from PySide6.QtWidgets import QInputDialog, QMessageBox

        from drawing.millwork.evidence import Note, Review
        from drawing.millwork.find_reviews import FEEDBACK, Candidate
        from drawing.ui.save_job import SaveJob

        self.w.show_page(7)
        w = self.w.wood
        actions = w.ai_review
        path = self.root / FEEDBACK
        path.write_text("{}", encoding="utf-8")
        with patch.object(actions, "import_file") as call, patch.object(QMessageBox, "information") as info:
            w.drop_files([path])
            call.assert_not_called()
            info.assert_called_once()
            w.product = SimpleNamespace(folder=self.root)
            w.drop_files([path.parent])
            call.assert_called_once_with(path)
        entries = [
            Candidate(path, Review("a", name, (Note("G0001", "一致", "已核"),))) for name in ("A", "B")
        ]
        with (
            patch.object(SaveJob, "run", return_value=("audit", entries)),
            patch.object(actions, "save") as preview,
        ):
            with patch.object(QInputDialog, "getItem", return_value=("", False)):
                actions.find()
            preview.assert_not_called()
            with patch.object(
                QInputDialog, "getItem", side_effect=lambda w, t, s, items, *a: (items[1], True)
            ):
                actions.find()
            self.assertEqual(preview.call_args.args[0], entries[1].review.payload())
            self.assertIsNone(actions.last_review)
        w.invalidate()
        w.dirty = False

    def test_imported_form_is_tracked_until_intentional_edits(self):
        from drawing.millwork.fields import example
        from drawing.millwork.form import save_json

        self.w.show_page(7)
        page = self.w.wood
        self.addCleanup(setattr, page, "dirty", False)
        path = save_json(example(), self.root / "定稿.json")
        page.drop_files([path])
        self.assertEqual(page.source_form, path)
        page.editor.widgets["title"].setText("在软件中修改需求")
        self.assertIsNone(page.source_form)
        self.assertTrue(page.dirty)

    def test_interview_requires_review_and_model_permission(self):
        from drawing.ai_transport import Config
        from drawing.millwork.interview import validate
        from drawing.millwork.plan import plan_house
        from drawing.ui.interview import Interview
        from drawing.ui.model_request import ModelRequest

        cfg = Config("http://127.0.0.1:8080/v1", "样板模型", api_key="sample")
        form = Interview(self.w, cfg)
        self.addCleanup(form.close)
        self.assertFalse(form.model.isEnabled())
        form.insert_sample()
        self.assertTrue(form.offline.isEnabled())
        form.local()
        self.assertEqual(form.table.rowCount(), 60)
        self.assertTrue(plan_house(form.payload).brief.ready)
        self.assertTrue(form.gaps.isHidden())
        form.select(False)
        self.assertFalse(form.apply.isEnabled())
        notes = validate(
            "宽1580，高2600",
            {"items": [dict(section="cabinets", field="width", value="1580", line=1, row=1)]},
            source="AI",
        )
        form.present(notes)
        self.assertFalse(form.gaps.isHidden())
        self.assertFalse(form.apply.isEnabled())
        form.select(True)
        self.assertEqual(form.payload["cabinets"], [{"width": 1580}])
        model = ModelRequest(self.w, cfg, "测试", "样板", "宽1580")
        self.addCleanup(model.close)
        self.assertFalse(model.send.isEnabled())
        model.yes.setChecked(True)
        self.assertTrue(model.send.isEnabled())
        model.endpoint.setText("http://127.0.0.1:8081/v1")
        self.assertFalse(model.yes.isChecked())
        self.assertEqual(model.key.text(), "")
        self.assertFalse(model.send.isEnabled())

    def test_interview_requires_explicit_exclusion_of_an_entire_component(self):
        from unittest.mock import patch

        from PySide6.QtWidgets import QDialog, QMessageBox

        from drawing.millwork.interview import SAMPLE, local_notes
        from drawing.ui.interview import Interview

        form = Interview(self.w, None)
        self.addCleanup(form.close)
        form.present(local_notes(SAMPLE.replace("宽 1540", "宽约 1540")))
        self.assertIn("C01", form.counts.text())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as question:
            form.accept()
            self.assertEqual(question.call_args.args[-1], QMessageBox.No)
            self.assertIn("C01", question.call_args.args[2])
            self.assertNotEqual(form.result(), QDialog.Accepted)
            form.create_new()
            self.assertEqual(question.call_count, 2)
            question.return_value = QMessageBox.Yes
            form.accept()
        self.assertEqual(form.result(), QDialog.Accepted)
        self.assertEqual(form.payload["cabinets"], [])

    def test_amendments_default_to_keeping_existing_values(self):
        from PySide6.QtCore import Qt

        from drawing.millwork.amendments import propose_changes
        from drawing.millwork.fields import example
        from drawing.ui.wood_changes import ChangesDialog

        change = {"cabinets": [{"id": "C01", "width": 1500}]}
        view = ChangesDialog(self.w, propose_changes(example(), change))
        self.addCleanup(view.close)
        self.assertFalse(view.use.isEnabled())
        self.assertEqual(view.payload["cabinets"][0]["width"], 1540)
        view.table.item(0, 0).setCheckState(Qt.Checked)
        self.assertTrue(view.use.isEnabled())
        self.assertEqual(view.payload["cabinets"][0]["width"], 1500)
        self.assertEqual(view.payload["walls"], example()["walls"])

    def test_feedback_dialog_repeated_cancel_accept_and_filter(self):
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import QDialog

        from drawing.millwork.evidence import audit_id, validate_review
        from drawing.millwork.inspection import Measure, Reading, compare
        from drawing.ui.wood_feedback import FeedbackDialog

        left = Measure("G0001", "层板", 870, 505, 18, 3)
        right = Measure("G0001", "层板", 872, 505, 18, 3)
        back = Measure("G0002", "背板", 800, 920, 9, 2)
        audit = compare(Reading([left, back]), Reading([right, back]))
        audit.dxf_id, audit.dwg_id = "A", "B"
        rows = [dict(code=p.code, conclusion="一致", reason="原话") for p in (left, back)]
        review = validate_review(audit, audit_id(audit), "样例", rows)
        for accept in (False, True, False, True):
            view = FeedbackDialog(self.w, audit, review)
            view.setAttribute(Qt.WA_DontShowOnScreen)
            self.assertEqual(view.pending, 1)
            self.assertEqual(view.table.rowCount(), 1)
            self.assertIn("872", view.basis.toPlainText())
            view.filter.setCurrentIndex(0)
            self.assertEqual(view.table.rowCount(), 2)
            view.search.setText("背板")
            self.assertEqual(view.table.rowCount(), 1)
            self.assertIn("背板", view.basis.toPlainText())
            view.search.setText("找不到")
            self.assertEqual(view.basis.toPlainText(), "")
            QTimer.singleShot(1, view.accept if accept else view.reject)
            self.assertEqual(view.exec(), QDialog.Accepted if accept else QDialog.Rejected)
            view.deleteLater()
            self.app.processEvents()

    def test_mcp_flags_and_correction_are_opt_in(self):
        import json

        from drawing.ui.mcp_setup import Connection

        dialog = Connection(self.w, self.root, review=True)
        self.addCleanup(dialog.close)

        def opts():
            servers = json.loads(dialog.code.toPlainText())["mcpServers"]
            return next(iter(servers.values()))["args"]

        flags = {"--share-details", "--allow-dwg", "--allow-output"}
        self.assertFalse(flags.intersection(opts()))
        for widget in (dialog.write, dialog.details, dialog.dwg):
            widget.setChecked(True)
        self.assertTrue(flags.issubset(opts()))
        dialog.details.setChecked(False)
        self.assertNotIn("--share-details", opts())
        self.w.show_page(8)
        page = self.w.correction
        self.assertFalse(page.ai.isEnabled())
        self.assertFalse(page.save.isEnabled())
        self.assertFalse(page.selected)

    def test_api_starts_only_when_requested_and_closes_with_window(self):
        from PySide6.QtWidgets import QLineEdit

        self.w.show_page(2)
        card = self.w.settings.api
        self.assertIsNone(card.service)
        card.port.setText("0")
        card.power.click()
        first = card.service
        self.assertTrue(first.running)
        self.assertEqual(card.key.echoMode(), QLineEdit.Password)
        self.assertIn(str(first.port), self.w.network_label.text())
        card.power.click()
        self.assertFalse(first.running)
        self.assertEqual(card.key.text(), "")
        card.power.click()
        second = card.service
        self.assertNotEqual(first.token, second.token)
        self.w.close()
        self.assertFalse(second.running)

    def test_price_editor_filters_groups_and_verified_preview(self):
        from unittest.mock import patch

        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QFileDialog, QLineEdit, QMessageBox

        from desktop_app import Qt
        from desktop_models import Project
        from drawing.offers.pricing import Pricing
        from drawing.offers.reader import read_offer
        from drawing.pipeline import export_to_stage
        from drawing.ui.price_dialog import FEES, GROUPS, LINES, RATES, PricingDialog

        result = export_to_stage(None, self.root, Project())
        path = self.root / result.workbook
        self.w.show_page(5)
        page = self.w.offers
        session = Pricing.open(path)
        copy = self.root / "已核价.xlsx"
        dialog = PricingDialog(page, session)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        dialog.resize(800, 485)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.views[RATES].isVisible())
        self.assertFalse(dialog.next_step.isEnabled())
        rates = dialog.models[RATES]
        self.assertEqual(rates.index(0, 1).data(), "待填")
        dialog.price.setText("130.05")
        dialog.batch()
        self.assertTrue(dialog.next_step.isEnabled())
        dialog.tabs.setCurrentIndex(0)
        lines = dialog.models[LINES]
        view = dialog.views[LINES]
        price = lines.index(1, 5)
        view.setCurrentIndex(price)
        view.edit(price)
        self.app.processEvents()
        cell = next(e for e in view.findChildren(QLineEdit) if e.isVisible())
        QTest.keyClicks(cell, "15")
        QTest.keyClick(cell, Qt.Key_Return)
        QTest.qWait(30)
        self.assertEqual(session.price(10), "15")
        dialog.undo()
        self.assertEqual(session.price(10), "130.05")
        dialog.redo()
        dialog.follow_group(lines.index(2, 3))
        self.assertTrue(dialog.views[GROUPS].isVisible())
        group = dialog.models[GROUPS]
        from drawing.ui.frame_review import FrameDialog

        def inspect(box):
            self.assertEqual(box.model.rows[0].label, "尺寸")
            self.assertIn("长 +20", box.info.toPlainText())
            box.buttons["right"].click()
            return box.result()

        with patch.object(FrameDialog, "exec", inspect):
            dialog.open_frames()
        self.assertEqual(group.location(dialog.views[GROUPS].currentIndex()), (5, 9))
        self.assertEqual(session.calc.states[12], "待核")
        self.assertTrue(group.setData(group.index(0, 2), "计入"))
        self.assertFalse(group.setData(group.index(1, 2), "计入"))
        dialog.follow_group(group.index(0, 1))
        self.assertEqual(lines.rowCount(), 1)
        self.assertEqual(lines.index(0, 0).data(), "12")
        charges = dialog.models[FEES]
        charges.setData(charges.index(0, 3), "10")
        QTest.qWait(30)
        self.assertEqual(session.calc.counts["计入"], 4)
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(copy), "")):
            dialog.save(True)
        self.assertTrue(dialog.ready)
        self.assertEqual(session.preview().offer, read_offer(copy).offer)
        page.loaded(read_offer(copy))
        page.edits["serial"].setText("EX-123")
        page.rebuild()
        page.retain_identity = True
        page.edit_requested = True

        def accept(box):
            box.save(True)
            return box.result()

        with patch.object(PricingDialog, "exec", accept), patch.object(QMessageBox, "information"):
            page.review_loaded(Pricing.open(copy))
        self.assertEqual(page.offer.identity.serial, "EX-123")
        self.assertEqual(page.offer.fees, 1)
        self.assertFalse(page.confirm.isChecked())

    def test_names_preview_selection_and_override(self):
        from desktop_app import Qt
        from drawing.naming.provider import Config
        from drawing.naming.suggest import plan_names
        from drawing.naming.types import Suggestion
        from drawing.ui.name_dialog import ProviderDialog

        w = self.w
        w.show_page(4)
        p = w.naming
        table = self.root / "加工.csv"
        table.write_text("编号,长,宽,厚,备注\nA,800,410,18,左侧板\nB,750,300,18,待核\n", encoding="utf8")
        ref = self.root / "样例.dxf"
        p.drop_files([ref, table])
        self.assertEqual(p.source.text(), str(table))
        self.assertEqual(p.reference.text(), str(ref))
        p.assign(None, True)
        p.loaded(plan_names(table))
        model = p.model
        self.assertEqual(model.rowCount(), 2)
        self.assertTrue(p.ai.isEnabled())
        self.assertFalse(p.save.isEnabled())
        dialog = ProviderDialog(
            p, model.items, Config("http://localhost:10080/v1", "sample", "demo"), model.items[1:]
        )
        self.addCleanup(dialog.close)
        self.assertEqual([r["id"] for r in dialog.selected], ["S1R3"])
        dialog.scope.setCurrentIndex(0)
        self.assertEqual(len(dialog.selected), 2)
        dialog.endpoint.textEdited.emit("https://elsewhere.example.org")
        self.assertEqual(dialog.key.text(), "")
        p.confirm.click()
        self.assertEqual(model.changes(), {"S1R2": "左侧板"})
        model.apply_ai({k: Suggestion(k, "背板", 0.99, "AI 建议", "") for k in ("S1R2", "S1R3")})
        self.assertEqual(model.changes(), {"S1R2": "左侧板"})
        self.assertEqual(len(model.ai), 1)
        p.filter.setCurrentIndex(5)
        self.assertEqual(model.rowCount(), 1)
        self.assertTrue(model.setData(model.index(0, 2), "活动层板", Qt.EditRole))
        self.assertEqual(model.changes(), {"S1R2": "左侧板", "S1R3": "活动层板"})
        self.assertTrue(p.save.isEnabled())
        p.filter.setCurrentIndex(6)
        self.assertEqual(model.rowCount(), 2)
        p.clear.click()
        self.assertEqual(model.rowCount(), 0)
        self.assertFalse(p.save.isEnabled())
        w.show_page(3)
        w.show_page(4)
        self.assertIs(w.pages.currentWidget(), p)

    def test_name_conflicts_require_explicit_choice(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QComboBox

        from desktop_app import Qt
        from drawing.naming.suggest import plan_names
        from drawing.naming.types import Suggestion

        self.w.show_page(4)
        p = self.w.naming
        path = self.root / "明细.csv"
        path.write_text("长边,短边,数量,备注\n810,390,1,左侧板\n", encoding="utf8")
        p.loaded(plan_names(path))
        p.model.apply_ai({"S1R2": Suggestion("S1R2", "右侧板", 0.99, "AI 建议", "示例")})
        p.confirm.click()
        self.assertFalse(p.save.isEnabled())
        self.assertTrue(p.report.isEnabled())
        p.filter.setCurrentIndex(3)
        p.search.setText("右侧板")
        self.assertEqual(len(p.model.visible), 1)
        index = p.model.index(0, 2)
        p.table.edit(index)
        self.app.processEvents()
        edit = p.table.findChild(QComboBox)
        self.assertEqual(edit.currentIndex(), -1)
        self.assertEqual(edit.count(), 2)
        QTest.keyClick(edit, Qt.Key_Escape)
        self.app.processEvents()
        self.assertFalse(p.model.accepted)
        p.table.edit(index)
        self.app.processEvents()
        edit = next(e for e in p.table.findChildren(QComboBox) if e.isVisible())
        edit.setCurrentIndex(0)
        edit.activated.emit(0)
        self.app.processEvents()
        self.assertEqual(p.model.changes(), {"S1R2": "左侧板"})

    def test_filter_changed_actions_and_search_reasons(self):
        from drawing.revisions.match import compare_documents

        first, second = self.root / "旧表.csv", self.root / "新表.csv"
        text = "编号,名称,长,宽,厚,数量,数量来源\nA,侧板,680,400,18,1,未写默认1\nB,门板,450,410,18,2,\n"
        first.write_text(text, encoding="utf8")
        second.write_text(text.replace("未写默认1", "").replace("410", "412"), encoding="utf8")
        self.w.show_page(6)
        p = self.w.comparison
        p.drop_files([first, second])
        p.loaded(compare_documents(first, second))
        p.scope.setCurrentText("处理变化")
        self.assertEqual(len(p.grid.order), 1)
        self.assertIn("未标件数", p.left.toPlainText())
        self.assertIn("改为计入 1 行", p.footer.text())
        p.search.setText("核对数量")
        self.assertEqual(len(p.grid.order), 1)
        p.search.setText("门板")
        self.assertEqual(len(p.grid.order), 0)

    def test_offline_help_wraps_code_and_searches_across_chapters(self):
        from PySide6.QtCore import Qt, QUrl

        from drawing.ui.manual import Manual

        self.w.show_page(7)
        view = Manual(self.w, Path(__file__).resolve().parents[1])
        view.setAttribute(Qt.WA_DontShowOnScreen)
        view.resize(654, 496)
        view.show()
        self.addCleanup(view.close)
        self.app.processEvents()
        self.assertEqual(view.chapters.currentIndex(), 2)
        self.assertEqual(view.page.horizontalScrollBar().maximum(), 0)
        view.follow(QUrl("MCP.md"))
        self.assertIn("cad_status", view.page.toPlainText())
        view.query.setText("API_TOKEN")
        view.search()
        self.assertEqual(view.chapters.currentIndex(), 4)
        markers = view.page.extraSelections()
        self.assertIn("API_TOKEN", markers[0].cursor.selectedText())
        view.step(-1)
        self.assertEqual(view.index, len(view.hits) - 1)
        view.step(1)
        self.assertEqual(view.index, 0)
        view.query.setText("不存在的词abcdef")
        view.search()
        self.assertEqual(view.counter.text(), "未找到")
        self.assertFalse(view.page.extraSelections())

    def test_revision_import_swap_and_filters(self):
        from drawing import examples
        from drawing.revisions.match import compare_documents

        root = examples.create_examples(self.root, "compare")
        self.w.show_page(6)
        p = self.w.comparison
        old, new = root / examples.OLD, root / examples.NEW
        p.drop_files([old, new])
        p.loaded(compare_documents(old, new))
        self.assertEqual(len(p.grid.order), 4)
        p.scope.setCurrentIndex(3)
        p.search.setText("活动层板")
        self.assertEqual(len(p.grid.order), 1)
        self.assertIn("764", p.left.toPlainText())
        self.assertIn("758", p.right.toPlainText())
        p.swap()
        self.assertEqual(p.inputs[1].text(), str(old))
        self.assertFalse(p.save.isEnabled())
        p.drop_files([self.root / "a.xlsx", self.root / "b.xlsx"])
        self.assertTrue(all(edit.isVisible() for edit in p.sheets))

    def test_sample_review_and_forget(self):
        from desktop_app import Qt, Window

        w = self.w
        self.assertFalse(w.run_button.isEnabled())
        w.sources.sample.click()
        w.details.edits["company"].setText("示例家居")
        w.details.edits["customer"].setText("客户甲")
        w.details.remember.setChecked(True)
        w.run_button.click()
        self.assertFalse(w.details.isEnabled())
        self.wait_until_done()
        self.assertEqual(len(w.finished), 1)
        self.assertNotIsInstance(w.finished[0][1], str)
        self.assertEqual(w.pages.currentIndex(), 1)
        self.assertEqual(len(list(self.output.rglob("*.xlsx"))), 1)
        panel = w.results
        self.assertIn("3 行待填价", panel.quote_status.text())
        w.resize(800, 460)
        self.app.processEvents()
        self.assertTrue(panel.compact)
        self.assertEqual(panel.table.horizontalScrollBar().maximum(), 0)
        panel.filter.setCurrentIndex(1)
        self.assertEqual(panel.model.rowCount(), 1)
        self.assertEqual(panel.model.columnCount(), 4)
        self.assertIn("B03", panel.detail.toPlainText())
        self.assertTrue(panel.related.isVisible())
        panel.related.click()
        self.assertTrue(panel.data.isChecked())
        self.assertEqual(panel.model.rowCount(), 2)
        self.assertIn("规格", panel.detail.toPlainText())
        panel.issues.click()
        self.assertEqual(panel.model.rowCount(), 1)
        self.assertEqual(panel.filter.currentIndex(), 1)
        panel.filter.setCurrentIndex(0)
        panel.search.setText("复尺")
        self.assertEqual(panel.model.rowCount(), 1)
        panel.search.setText("肯定不匹配")
        self.assertEqual(panel.model.rowCount(), 0)
        self.assertFalse(panel.copy_button.isEnabled())
        self.assertFalse(panel.related.isVisible())
        panel.back_button.click()
        self.assertEqual(w.pages.currentIndex(), 0)
        self.assertTrue(w.details.isEnabled())
        self.assertTrue(self.profile.exists())
        self.assertNotIn("客户甲", self.profile.read_text(encoding="utf-8"))
        w.details.clear_customer.click()
        self.assertEqual(w.details.edits["customer"].text(), "")
        self.assertEqual(w.details.edits["company"].text(), "示例家居")
        second = Window(self.output, self.profile)
        second.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(second.close)
        self.assertEqual(second.details.edits["company"].text(), "示例家居")
        self.assertEqual(second.details.edits["customer"].text(), "")
        second.details.remember.setChecked(False)
        self.assertFalse(self.profile.exists())

    def test_cancel_keeps_completed_previous_file_and_allows_retry(self):
        w = self.w
        w.sources.sample.click()
        self.output.mkdir()
        existing = self.output / "已有工作簿.xlsx"
        existing.write_bytes(b"keep")
        w.run_button.click()
        self.assertTrue(w.jobs.active)
        w.jobs.cancel()
        self.wait_until_done()
        self.assertIsNone(w.jobs.process)
        self.assertIsNone(w.jobs.connection)
        self.assertEqual(list(self.output.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertTrue(w.run_button.isEnabled())
        self.assertFalse(self.profile.exists())
        self.assertIn("停止", w.subtitle.text())
        w.run_button.click()
        self.wait_until_done()
        self.assertEqual(len(list(self.output.rglob("*.xlsx"))), 2)
        self.assertEqual(existing.read_bytes(), b"keep")

    def test_batch_isolates_failure_and_reloads_file_results(self):
        w = self.w
        bad = self.root / "只有表头.csv"
        good = self.root / "清单.csv"
        bad.write_text("名称,规格", encoding="utf-8")
        good.write_text("编号,名称,规格,数量,单价\n0001,板件,1200*500*18,2,0", encoding="utf-8")
        w.sources.add_paths([bad, good, good])
        self.assertEqual(len(w.sources.files), 2)
        w.run_button.click()
        self.wait_until_done()
        self.assertEqual(len(w.finished), 2)
        self.assertIn("只有表头", w.finished[0][1])
        self.assertEqual(w.finished[1][1].counts["included"], 1)
        self.assertEqual(len(list(self.output.iterdir())), 1)
        self.assertEqual(w.results.selector.currentIndex(), 1)
        self.assertTrue(w.results.book.isEnabled())
        self.assertIn("未发现", w.results.detail.toPlainText())
        self.assertIn("¥0.00", w.results.quote_status.text())
        w.results.selector.setCurrentIndex(0)
        self.assertIn("表头", w.results.failure_message.text())
        self.assertFalse(w.results.book.isEnabled())
        w.results.selector.setCurrentIndex(1)
        self.assertTrue(w.results.book.isEnabled())

    def test_settings_validation(self):
        w = self.w
        s = w.settings
        s.stock.setChecked(True)
        with self.assertRaisesRegex(ValueError, "长度"):
            s.project(w.details)
        s.length.setText("2440")
        s.width.setText("1220")
        s.prices["米"].setText("-1")
        with self.assertRaisesRegex(ValueError, "单价"):
            s.project(w.details)
        s.prices["米"].setText("0")
        s.prices["平方"].setText("108.25")
        s.frames.setText("FRAME, 图框，工程图框")
        s.layouts.setText("Model；Layout1")
        project = s.project(w.details)
        self.assertEqual(project.sheet_size, (2440, 1220))
        self.assertEqual(project.prices, {"米": 0, "平方": 108.25})
        self.assertEqual(project.frame_layers, ("FRAME", "图框", "工程图框"))
        self.assertEqual(project.layouts, ("Model", "Layout1"))
        s.reset_button.click()
        self.assertIsNone(s.project(w.details).sheet_size)
        self.assertEqual(s.project(w.details).prices, {})
