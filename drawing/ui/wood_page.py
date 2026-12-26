# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""全屋出图工作台。按需求、定位、人工试画确认和交付四个步骤管理状态。"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from desktop_style import Choice, button, field, frame, label, layout
from drawing.ai_transport import Config
from drawing.millwork.fields import example, template
from drawing.millwork.form import WORD_TEMPLATE, load_form, save_form, save_json
from drawing.millwork.native import ready
from drawing.millwork.plan import plan_house
from drawing.millwork.sample_preview import CHECKS, load_sample
from drawing.millwork.workflow import BRIEF, RECEIPT, SAMPLE_PDF, deliver, make_sample, review_pair

from .offer_preview import Preview
from .save_job import SaveJob
from .wood_editor import BriefEditor
from .wood_review import ReviewActions
from .wood_sketch import WallSketch


def _folder(path):
    return str(path if path.exists() else path.parent)


class WoodPage(QWidget):
    STEPS = ("1   填写需求", "2   核对定位", "3   确认试画", "4   查看成品")

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("page")
        self.sample_dir = None
        self.sample_view = None
        self.source_form = None
        self.product = None
        self.latest_check = None
        self.plan = None
        self.model_config = Config.environment()
        self.dirty = False
        self.outer = layout(self, vertical=True, margin=(24, 20, 24, 17), gap=12)
        head = layout(gap=8)
        head.addWidget(label("全屋出图", "heading"))
        head.addStretch()
        self.demo = button("示例", lambda: self.replace(example()), "flat", "sample")
        self.interview_button = button("对话整理", self.interview, "flat", "rename")
        self.load = button("导入需求", self.open_form, "", "folder")
        self.save = button("保存需求", self.export_form, "", "file")
        self.tools = button("更多")
        more = QMenu(self.tools)
        more.addAction("从沟通记录整理需求", self.interview)
        more.addAction("保存当前需求书", self.export_form)
        more.addAction("导出空白 Word 需求书", lambda: self.export_form(blank=True))
        more.addAction("新建空白项目", lambda: self.replace(template()))
        more.addAction("从试画目录继续", self.resume)
        more.addAction("打开成品继续复核", self.reopen)
        more.addAction("复核已有 DXF 与 DWG", self.recheck)
        more.addAction("打开已有交叉核验表", self.choose_report)
        more.addAction("更改输出目录", self.choose_output)
        more.addAction("AI 对话与 MCP 接入", self.ai_setup)
        self.tools.setMenu(more)
        for control in (self.demo, self.interview_button, self.load, self.save, self.tools):
            head.addWidget(control)
        self.outer.addLayout(head)
        self.steps = []
        step = layout(gap=5)
        for i, name in enumerate(self.STEPS):
            b = button(name, lambda _=False, n=i: self.jump(n), "tab")
            b.setCheckable(True)
            self.steps.append(b)
            step.addWidget(b, 1)
        self.outer.addLayout(step)
        self.stack = QStackedWidget()
        self.outer.addWidget(self.stack, 1)
        self.editor = BriefEditor(owner)
        self.editor.changed.connect(self.invalidate)
        self.stack.addWidget(self.editor)
        self.stack.addWidget(self._check_card())
        self.stack.addWidget(self._proof_card())
        self.stack.addWidget(self._result_card())
        foot = layout(gap=9)
        self.location = button("", self.choose_output, "bare", "folder")
        self.location.setMinimumWidth(100)
        self.location.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.back = button("上一步", self.previous, "flat", "back")
        self.next = button("检查需求", self.advance, "primary", "run")
        foot.addWidget(self.location, 1)
        foot.addWidget(self.back)
        foot.addWidget(self.next)
        self.outer.addLayout(foot)
        self.jump(0)

    def _check_card(self):
        main = frame()
        self.check_box = layout(main, vertical=True, margin=16, gap=9)
        self.summary = label("", "lead", wrap=True)
        self.check_box.addWidget(self.summary)
        self.component = Choice()
        self.component.setAccessibleName("选择要试画的构件")
        self.component.currentIndexChanged.connect(self.selection)
        self.check_box.addWidget(self.component)
        bar = layout(gap=15)
        self.sketch = WallSketch()
        bar.addWidget(self.sketch, 5)
        right = layout(vertical=True, gap=8)
        self.advice = label("", "detail", wrap=True)
        right.addWidget(self.advice)
        self.notes = QListWidget()
        self.notes.setWordWrap(True)
        self.notes.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.notes.setStyleSheet(
            "QListWidget{background:white;border:0;color:#6D4B20;font-size:13px;} QListWidget::item{background:#FEF7EB;border-radius:6px;margin-bottom:5px;padding:7px;} QListWidget::item:selected{color:#743C05;background:#FFE9C7;}"
        )
        self.notes.itemActivated.connect(self.revise)
        self.notes.itemDoubleClicked.connect(self.revise)
        self.notes.setMinimumHeight(58)
        right.addWidget(self.notes, 1)
        self.jump_button = button("回到所选项", lambda: self.revise(self.notes.currentItem()), "flat", "back")
        actions = layout(gap=6)
        actions.addWidget(self.jump_button)
        self.follow_up = button("整理追问", self.ask_missing, "flat", "rename")
        actions.addWidget(self.follow_up)
        actions.addStretch()
        right.addLayout(actions)
        bar.addLayout(right, 4)
        self.check_box.addLayout(bar, 1)
        self.native_state = label("", "note", wrap=True)
        self.check_box.addWidget(self.native_state)
        return main

    def _proof_card(self):
        main = QWidget()
        box = layout(main, vertical=True, gap=8)
        self.preview = Preview()
        self.preview.size.setChecked(False)
        box.addWidget(self.preview.panel, 1)
        line = layout()
        self.accept = QCheckBox("我已核对试画，同意生成整套图")
        self.accept.toggled.connect(self.update_confirm)
        line.addWidget(self.accept)
        self.browse_sample = button("试画文件", lambda: self.browse(self.sample_dir), "flat", "folder")
        line.addStretch()
        self.look = button("三维试画", self.show_3d, "flat", "compare")
        self.sample_sheet = button("核验表", self.show_sample_book, "flat", "sheet")
        line.addWidget(self.look)
        line.addWidget(self.sample_sheet)
        line.addWidget(self.browse_sample)
        box.addLayout(line)
        line = layout()
        self.code = field("校样末页 8 位确认码", 12)
        self.reviewer = field("确认人姓名", 64)
        for control in (self.reviewer, self.code):
            control.textChanged.connect(self.update_confirm)
            line.addWidget(control, 1)
        box.addLayout(line)
        return main

    def _result_card(self):
        main = QWidget()
        box = layout(main, vertical=True, gap=10)
        self.report = label("", "lead", wrap=True)
        head = layout()
        head.addWidget(self.report, 1)
        self.stock = button("原板试排", self.stock_dialog, "flat", "sheet")
        head.addWidget(self.stock)
        self.estimate = button("转报价", self.quote, "primary", "sheet")
        head.addWidget(self.estimate)
        box.addLayout(head)
        self.final_view = Preview()
        self.final_view.size.setChecked(False)
        box.addWidget(self.final_view.panel, 1)
        row = layout()
        self.final_info = label("", "detail", wrap=True)
        row.addWidget(self.final_info, 1)
        self.ai_review = ReviewActions(self)
        row.addWidget(self.ai_review.control)
        self.remeasure = button("复测图纸", self.measure_current, "flat", "compare")
        row.addWidget(self.remeasure)
        self.checks = button("查看核验表", self.open_report, "", "sheet")
        row.addWidget(self.checks)
        box.addLayout(row)
        return main

    def update_path(self):
        fm = self.location.fontMetrics()
        path = str(self.owner.output)
        self.location.setText(fm.elidedText(path, Qt.ElideMiddle, max(80, self.location.width() - 48)))
        self.location.setToolTip("点击更改输出目录\n" + path)

    def choose_output(self):
        self.owner.choose_output()
        self.update_path()

    def browse(self, path):
        if path is None or not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self, "未能打开", "请确认文件仍在原位置并且已安装关联软件。")

    def choose_report(self):
        from .check_book import show_book

        path, _ = QFileDialog.getOpenFileName(
            self, "选择 03 交叉核验工作簿", _folder(self.owner.output), "交叉核验表 (*.xlsx)"
        )
        if path:
            show_book(self, Path(path))

    def open_report(self):
        from .check_book import show_book

        job = self.ai_review.product or (self.latest_check[0] if self.latest_check else self.product)
        name = "03_交叉核验与AI复核.xlsx" if self.ai_review.product else "03_交叉核验.xlsx"
        attached = self.plan if self.plan and job.brief_id == self.plan.brief.digest else None
        show_book(self, job.folder / name, attached, job.report_id)

    def ask_missing(self):
        from .wood_questions import QuestionsDialog

        if not self.plan or not self.plan.brief.issues:
            return
        dialog = QuestionsDialog(self, self.plan.brief, self.editor.payload())
        use = dialog.exec() == QDialog.Accepted
        answer = dialog.reply.toPlainText()
        dialog.deleteLater()
        if use and answer.strip():
            self.interview(initial=answer)

    def interview(self, checked=False, *, initial=""):
        from .interview import Interview

        current = self.editor.payload()
        dialog = Interview(self, self.model_config, current if current != template() else None)
        if initial:
            dialog.text.setPlainText(initial)
        accepted = dialog.exec() == QDialog.Accepted
        self.model_config = dialog.config
        data, merged = dialog.payload, dialog.merged
        dialog.deleteLater()
        if not accepted or not data:
            return
        if (
            not merged
            and current != template()
            and QMessageBox.question(
                self,
                "建立新草稿",
                "用已核对的对话结果替换当前表单？未保存的修改会丢失，已保存的文件保持不变。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        self.invalidate()
        self.editor.load(data)

    def ai_setup(self):
        from .mcp_setup import connection_dialog

        connection_dialog(self, self.owner.output)

    def invalidate(self):
        self.dirty = True
        self.ai_review.reset()
        self.latest_check = None
        self.plan = self.product = self.sample_dir = self.source_form = None
        self.sample_view = None
        self.preview.clear()
        self.final_view.clear()
        self._clear_confirmation()
        self.jump(0)

    def _clear_confirmation(self):
        self.accept.setChecked(False)
        self.code.clear()
        self.reviewer.clear()

    def confirm_replace(self):
        return (
            not self.dirty
            or QMessageBox.question(
                self,
                "保留需求修改",
                "当前需求尚未保存。放弃本页修改并继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def replace(self, payload):
        if not self.confirm_replace():
            return False
        self.invalidate()
        self.editor.load(payload)
        self.dirty = False
        return True

    def open_form(self):
        name, _ = QFileDialog.getOpenFileName(
            self, "导入全屋木作需求书", _folder(self.owner.output), "需求书 (*.docx *.json)"
        )
        if name:
            self.drop_files([name])

    def drop_files(self, paths):
        if len(paths) != 1:
            QMessageBox.information(
                self, "导入需求书", "请只选择一份需求书、试画目录、成品目录或 AI 复核意见。"
            )
            return
        from drawing.millwork.find_reviews import FEEDBACK

        path = Path(paths[0])
        if path.name == FEEDBACK or (path.is_dir() and (path / FEEDBACK).is_file()):
            if not self.product:
                QMessageBox.information(self, "请先打开成品", "请先打开对应的全屋出图目录，再拖入复核意见。")
            else:
                self.ai_review.import_file(path / FEEDBACK if path.is_dir() else path)
            return
        if path.name == "出图记录.json" or (path.is_dir() and (path / "出图记录.json").is_file()):
            self.load_product(path if path.is_dir() else path.parent)
            return
        if path.is_dir() or path.name in (RECEIPT, SAMPLE_PDF):
            self.restore(path if path.is_dir() else path.parent)
            return
        try:
            if self.replace(load_form(path)):
                self.source_form = path
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法导入需求", str(exc))

    def export_form(self, checked=False, *, blank=False):
        filters = "空白需求书 (*.docx)" if blank else "Word 需求书 (*.docx);;结构化需求 (*.json)"
        name, chosen = QFileDialog.getSaveFileName(
            self,
            "保存需求书",
            str(self.owner.output / WORD_TEMPLATE),
            filters,
            options=QFileDialog.DontConfirmOverwrite,
        )
        if not name:
            return
        is_json = not blank and (Path(name).suffix.lower() == ".json" or ".json" in chosen)
        dest = Path(name).with_suffix(".json" if is_json else ".docx")
        result = SaveJob(
            self, save_json if is_json else save_form, template() if blank else self.editor.payload(), dest
        ).run()
        if result:
            if not blank:
                self.source_form = result
                self.dirty = False
            QMessageBox.information(self, "需求书已保存", str(result))

    def jump(self, n):
        self.stack.setCurrentIndex(n)
        self.next.setText(("检查需求", "开始试画", "确认并出整套图", "打开成品目录")[n])
        self.next.setEnabled(True)
        self.back.setVisible(n > 0)
        self.back.setText("返回需求" if n in (1, 3) else "上一步")
        self.save.setVisible(n < 3 and self.width() > 695)
        for i, b in enumerate(self.steps):
            b.setChecked(i == n)
            b.setEnabled(
                (True, self.plan is not None, self.sample_dir is not None, self.product is not None)[i]
            )
        if n == 1:
            self.next.setEnabled(self.plan.brief.ready)
        if n == 2:
            self.update_confirm()
        self.update_path()

    def previous(self):
        self.jump(1 if self.stack.currentIndex() == 2 else 0)

    def advance(self):
        action = (self.check, self.sample, self.generate, lambda: self.browse(self.product.folder))
        action[self.stack.currentIndex()]()

    def check(self):
        result = SaveJob(self, plan_house, self.editor.payload(), caption="核对尺寸、定位和柜体结构…").run()
        if result is None:
            return
        self.display_plan(result)

    def display_plan(self, result):
        self.plan = result
        ok = self.plan.brief.ready
        issues = self.plan.brief.issues
        count = sum(i.level != "提示" for i in issues)
        self.summary.setText(
            f"共 {len(result.walls)} 面墙，{len(result.units)} 个构件，{result.count} 件板件。请选择一项试画。"
            if ok
            else f"还有 {count} 个问题需要处理。请选择一项返回修改。"
        )
        self.component.blockSignals(True)
        self.component.clear()
        if ok:
            for u in result.units:
                w = result.walls[u.wall]
                self.component.addItem(
                    f"{u.title}   /   {w['room']}   {w['face']}   /   {len(u.positions)} 件", u.key
                )
        self.component.blockSignals(False)
        self.component.setVisible(ok)
        self.sketch.setVisible(ok)
        self.selection()
        self.notes.clear()
        self.advice.setText(
            "绿色框标出试画范围。请核实以下提示。"
            if ok and issues
            else "双击问题可定位到相关记录。"
            if issues
            else "未发现输入冲突。请对照试画核实接法和开门方向。"
        )
        for issue in sorted(issues, key=lambda s: s.level == "提示"):
            item = QListWidgetItem(issue.level + "    " + issue.message)
            item.setData(Qt.UserRole, issue.field)
            self.notes.addItem(item)
        self.jump_button.setVisible(bool(issues))
        self.follow_up.setVisible(bool(issues))
        if issues:
            self.notes.setCurrentRow(0)
        self.native_state.setText(
            (
                "已检测到 AutoCAD。将生成局部 DXF、DWG、PDF 和两路核验表。"
                if ready()
                else "本机可生成 DXF 与 PDF 试画。交付 DWG 及原生实测需在已授权的 AutoCAD 电脑继续。"
            )
            if ok
            else "未确认的尺寸和缺失参数不会自动补填。"
        )
        self.jump(1)

    def selection(self):
        if self.plan:
            current = self.component.currentData()
            self.sketch.display(self.plan, current)
            if self.sample_view and self.sample_view.unit.key != current:
                self.sample_dir = self.sample_view = None
                self.steps[2].setEnabled(False)
                self.preview.clear()
                self._clear_confirmation()

    def revise(self, item):
        if item is not None:
            self.jump(0)
            self.editor.locate(item.data(Qt.UserRole))

    def sample(self):
        func = partial(
            make_sample,
            self.editor.payload(),
            self.owner.output,
            self.component.currentData(),
            source_form=self.source_form,
        )
        job = SaveJob(self, func, caption="试画局部构件并重新读取图纸…", steps=True).run()
        if job:
            self.dirty = False
            self.show_sample(job.folder)

    def show_sample(self, folder):
        self._clear_confirmation()
        view = SaveJob(self, load_sample, self.plan, folder, caption="回读试画板件、核对需求和校样…").run()
        if not view:
            return
        try:
            self.component.setCurrentIndex(self.component.findData(view.unit.key))
            self.preview.clear()
            self.preview.set_pdf(view.pdf)
        except Exception as exc:
            self.sample_view = self.sample_dir = None
            self.steps[2].setEnabled(False)
            QMessageBox.warning(self, "校样无法预览", str(exc))
            return
        self.ai_review.reset()
        self.sample_dir = folder
        self.sample_view = view
        self.sample_sheet.setVisible(bool(view.report_id))
        self.product = None
        self.jump(2)

    def show_3d(self):
        from .sample_view import SampleDialog

        if self.sample_view:
            dialog = SampleDialog(self, self.sample_view)
            dialog.exec()
            dialog.deleteLater()

    def show_sample_book(self):
        from .check_book import show_book

        view = self.sample_view
        if view and view.report_id:
            show_book(self, self.sample_dir / CHECKS, view.scope, view.report_id)

    def resume(self):
        name = QFileDialog.getExistingDirectory(
            self, "选择包含校样和试画记录的目录", _folder(self.owner.output)
        )
        if name:
            self.restore(Path(name))

    def restore(self, folder):
        if not (folder / RECEIPT).is_file() or not (folder / SAMPLE_PDF).is_file():
            QMessageBox.warning(self, "缺少试画文件", "请选择包含试画校样和试画记录的原始目录。")
            return
        try:
            data = load_form(folder / BRIEF)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法继续试画", str(exc))
            return
        if self.replace(data):
            self.check()
            if self.plan and self.plan.brief.ready:
                self.show_sample(folder)

    def update_confirm(self):
        if hasattr(self, "next") and self.stack.currentIndex() == 2:
            code = self.code.text().strip().replace(" ", "").replace("-", "")
            self.next.setEnabled(
                bool(
                    self.accept.isChecked()
                    and self.reviewer.text().strip()
                    and len(code) == 8
                    and code.isdigit()
                )
            )

    def generate(self):
        if self.sample_dir is None or not self.accept.isChecked():
            return

        def original(name):
            from drawing.mcp.workspace import FOLDER, Workspace

            if self.sample_dir.parent.name != FOLDER:
                raise ValueError("原始工作区已变化。")
            return Workspace(self.sample_dir.parent.parent).brief(name)

        func = partial(
            deliver,
            self.editor.payload(),
            self.owner.output,
            self.sample_dir,
            code=self.code.text(),
            reviewer=self.reviewer.text(),
            confirmed=self.accept.isChecked(),
            resolve_origin=original,
            source_form=self.source_form,
        )
        result = SaveJob(self, func, caption="核对确认码和试画版本…", steps=True).run()
        if result:
            self.show_product(result)

    def reopen(self):
        name = QFileDialog.getExistingDirectory(
            self, "选择包含出图记录的成品目录", _folder(self.owner.output)
        )
        if name:
            self.load_product(Path(name))

    def load_product(self, folder):
        from drawing.millwork.archive import reopen_delivery

        restored = SaveJob(self, reopen_delivery, folder, caption="核对成品图、需求版本和交付记录…").run()
        if not restored:
            return
        plan, result = restored
        if self.replace(plan.brief.data):
            self.display_plan(plan)
            self.show_product(result)

    def show_product(self, result):
        self._clear_confirmation()
        self.ai_review.reset()
        self.product = result
        self.latest_check = None
        self.report.setText(f"{result.phase}    /    {result.count} 件板件")
        q = result.verification
        self.final_info.setText(
            f"板件一致 {q['一致']} 条    差异 {q['差异']} 条    无法核验 {q['无法核验']} 处    "
            + (f"图面差异 {q['图面差异']} 处" if q.get("图面差异") is not None else "图面请复测")
        )
        try:
            self.final_view.set_pdf((result.folder / "全屋校对图.pdf").read_bytes())
        except Exception:
            self.final_view.clear("预览无法加载，请从成品目录打开 PDF。")
        self.jump(3)

    def stock_dialog(self):
        from .stock_dialog import StockDialog

        if self.product and self.plan:
            dialog = StockDialog(self)
            dialog.exec()
            dialog.deleteLater()

    def quote(self):
        from .wood_quote import to_offer

        to_offer(self)

    def measure_current(self):
        """只测当前成品，避免在文件对话框误选其他版本。外部副本仍从更多菜单进入。"""
        from drawing.millwork.archive import remeasure_delivery

        if not self.product:
            return
        previous = self.ai_review.last_review
        operation = partial(
            remeasure_delivery,
            self.product,
            self.owner.output,
            review=previous[1].payload() if previous else None,
        )
        checked = SaveJob(self, operation, caption="重开本套 DWG，复测轮廓、实体与标注…").run()
        if checked:
            result, audit = checked
            self.latest_check = checked
            if previous:
                self.ai_review.show_review(result, audit, previous[1])
            else:
                q = result.verification
                self.report.setText(f"已复测    /    {q['DXF件数']} 件 DXF    /    {q['DWG件数']} 件 DWG")
                self.final_info.setText(
                    f"板件差异 {q['差异']} 条    无法核验 {q['无法核验']} 处    图面差异 {q['图面差异']} 处"
                )
            self.open_report()

    def recheck(self):
        directory = self.product.folder if self.product else self.owner.output
        dxf, _ = QFileDialog.getOpenFileName(self, "选择出图 DXF", _folder(directory), "DXF 图纸 (*.dxf)")
        if not dxf:
            return
        dwg, _ = QFileDialog.getOpenFileName(
            self, "选择配套 DWG 进行独立测量", str(Path(dxf).parent), "DWG 图纸 (*.dwg)"
        )
        if dwg:
            result = SaveJob(
                self, review_pair, Path(dxf), Path(dwg), self.owner.output, caption="重新测量 DWG 并核对 DXF…"
            ).run()
            if result:
                q = result.verification
                QMessageBox.information(
                    self,
                    "复核完成",
                    f"板件一致 {q['一致']} 条，差异 {q['差异']} 条，无法核验 {q['无法核验']} 处。图面差异 {q['图面差异']} 处。\n{result.folder}",
                )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "location"):
            return
        compact = self.height() < 650 or self.width() < 810
        self.outer.setContentsMargins(*((10, 9, 10, 10) if compact else (24, 20, 24, 17)))
        self.outer.setSpacing(6 if compact else 12)
        self.check_box.setContentsMargins(*((8, 6, 8, 6) if compact else (16, 16, 16, 16)))
        self.check_box.setSpacing(5 if compact else 9)
        self.editor.unit.setVisible(self.width() > 800)
        self.demo.setText("示例" if compact else "加载示例")
        self.save.setVisible(self.stack.currentIndex() < 3 and self.width() > 695)
        self.interview_button.setText("对话" if self.width() < 695 else "对话整理")
        self.update_path()
