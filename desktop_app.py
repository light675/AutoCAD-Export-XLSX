# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""图纸出表图形入口。依赖 Qt Widgets，所有图纸解析均在本机独立进程执行。"""

from __future__ import annotations

import json
import multiprocessing
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    # 必须在载入 Qt 前分流 PyInstaller 的子进程，否则会递归启动桌面窗口。
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["--mcp"] or (
        getattr(sys, "frozen", False) and Path(sys.executable).stem.endswith("MCP")
    ):
        from drawing.mcp.server import main as stdio_main

        sys.exit(stdio_main(sys.argv[2:] if sys.argv[1:2] == ["--mcp"] else sys.argv[1:]))

from PySide6.QtCore import QLibraryInfo, QStandardPaths, Qt, QTimer, QTranslator
from PySide6.QtGui import QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from desktop_forms import Details, Settings, Sources
from desktop_jobs import Jobs
from desktop_models import APP_TITLE, DEMO_NAME, VERSION, read_profile, save_profile
from desktop_results import Results
from desktop_style import STYLE, button, frame, label, layout, scroll_panel
from desktop_visuals import GREEN, MUTED, app_icon, brand, icon
from drawing.ui.studio import Studio
from drawing.ui.studio_style import STYLE as STUDIO_STYLE


def app_folder():
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def help_dialog(owner):
    from drawing.ui.manual import Manual

    view = Manual(owner, app_folder())
    view.exec()
    view.deleteLater()


class Window(QMainWindow):
    # 0 至 8 保留既有组件的页码，侧栏只提供设计对话与表格导出两个一级入口。
    STUDIO = 9

    def __init__(self, output=None, profile=None, *, load_company=True):
        super().__init__()
        self.setWindowTitle(APP_TITLE + "  ·  AI 对话与 DXF 导出")
        self.setMinimumSize(790, 420)
        self.setAcceptDrops(True)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1250, screen.width() - 40), min(840, screen.height() - 48))
        self.output = Path(output) if output else app_folder() / "导出结果"
        self.profile = (
            Path(profile)
            if profile
            else Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "company.json"
        )
        self.jobs = Jobs(self)
        self.jobs.started.connect(self.started)
        self.jobs.progress.connect(self.stage_changed)
        self.jobs.finished_file.connect(self.file_done)
        self.jobs.finished.connect(self.batch_done)
        self.elapsed = QTimer(self)
        self.elapsed.setInterval(500)
        self.elapsed.timeout.connect(self.tick)
        self.finished = []
        base = QWidget()
        base.setObjectName("canvas")
        self.setCentralWidget(base)
        root = layout(base, gap=0)
        self.sidebar = frame("sidebar")
        self.sidebar.setFixedWidth(215)
        root.addWidget(self.sidebar)
        self.pages = QStackedWidget()
        root.addWidget(self.pages, 1)
        nav = layout(self.sidebar, vertical=True, margin=(15, 25, 15, 20), gap=6)
        self.nav_layout = nav
        logo = layout(margin=(6, 0, 0, 0), gap=9)
        mark = label()
        mark.setPixmap(brand(39))
        logo.addWidget(mark)
        brand_text = layout(vertical=True, gap=1)
        brand_text.addWidget(label(APP_TITLE, "brand"))
        brand_text.addWidget(label("木作设计助手", "brandSub"))
        logo.addLayout(brand_text)
        logo.addStretch()
        nav.addLayout(logo)
        nav.addSpacing(15)
        self.group = QButtonGroup(self)
        self.nav = []
        for i, title, glyph in ((self.STUDIO, "AI 对话", "chat"), (0, "DXF 导出", "sheet")):
            item = button(
                "  " + title, lambda checked=False, i=i: self.show_page(i), "nav", glyph, color="#CEEEE6"
            )
            item.setCheckable(True)
            self.group.addButton(item, i)
            self.nav.append(item)
            nav.addWidget(item)
        nav.addSpacing(5)
        self.studio = Studio(self)
        nav.addWidget(self.studio.shelf, 1)
        self.export_space = QWidget()
        self.export_space.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        nav.addWidget(self.export_space, 1)
        self.tools = button("  更多工具", style="sideAction", glyph="tools", color="#C2DBD6")
        menu = QMenu(self.tools)
        self.tool_actions = {}
        for index, title, glyph in [
            (1, "核查结果", "checks"), (2, "导出设置", "settings"),
            (4, "智能补名", "rename"), (5, "客户报价", "sheet"), (6, "版本对照", "compare"),
            (3, "三维柜体", "cube"), (7, "全屋出图", "house"), (8, "DXF 校订", "rename"),
        ]:
            if index == 3:
                menu.addSeparator()
            action = menu.addAction(icon(glyph), title)
            action.triggered.connect(lambda checked=False, i=index: self.show_page(i))
            self.tool_actions[index] = action
        self.tools.setMenu(menu)
        nav.addWidget(self.tools)
        self.help_button = button("  使用说明", lambda: help_dialog(self), "sideAction", "help", color="#C2DBD6")
        nav.addWidget(self.help_button)
        line = frame("line")
        line.setStyleSheet("background:#345B56;")
        nav.addWidget(line)
        status = layout(margin=(11, 12, 0, 0), gap=7)
        self.network_icon = label()
        status.addWidget(self.network_icon)
        self.network_label = label("本机文件", "navSmall")
        self.network_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        status.addWidget(self.network_label, 1)
        nav.addLayout(status)
        version = layout(margin=(12, 2, 0, 4))
        version.addWidget(label(f"v{VERSION}   ·   light675", "navSmall"))
        nav.addLayout(version)

        work = QWidget()
        work.setObjectName("page")
        whole = layout(work, vertical=True, gap=0)
        self.work_scroll, body = scroll_panel()
        whole.addWidget(self.work_scroll, 1)
        heading = layout(gap=4)
        heading.addWidget(label("DXF 导出", "heading"))
        heading.addStretch()
        self.active_settings = label("", "small")
        heading.addWidget(self.active_settings)
        heading.addSpacing(5)
        self.scanner = button("扫描仪", self.scan_input, "flat", "search")
        self.scanner.setToolTip("连接 Windows 扫描仪或选择扫描文件")
        heading.addWidget(self.scanner)
        self.options = button("导出设置", lambda: self.show_page(2), "flat", "settings")
        heading.addWidget(self.options)
        body.addLayout(heading)
        self.subtitle = label("", "note", wrap=True)
        body.addWidget(self.subtitle)
        self.sources = Sources()
        body.addWidget(self.sources)
        self.details = Details()
        body.addWidget(self.details)
        body.addStretch()
        self.settings = Settings(lambda: self.show_page(0))
        self.results = Results(
            lambda: self.show_page(0), self.open_cabinet, self.resume_review, self.open_offer
        )
        self.api_status = ""
        self.settings.api.changed.connect(self.update_network)
        self.studio.network_changed.connect(self.update_network)
        self.update_network()
        self.cabinet = None
        self.naming = None
        self.offers = None
        self.comparison = None
        self.wood = None
        self.correction = None
        for page in [work, self.results, self.settings.page, *(QWidget() for _ in range(6)), self.studio]:
            self.pages.addWidget(page)

        foot = frame("footer")
        whole.addWidget(foot)
        bar = layout(foot, margin=(26, 14, 26, 14), gap=14)
        self.output_panel = QWidget()
        path = layout(self.output_panel, gap=8)
        folder = label()
        folder.setPixmap(icon("folder", MUTED).pixmap(21, 21))
        path.addWidget(folder)
        location = layout(vertical=True, gap=3)
        location.addWidget(label("输出目录", "small"))
        self.directory = label("", "detail")
        self.directory.setMinimumWidth(60)
        self.directory.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        location.addWidget(self.directory)
        path.addLayout(location, 1)
        self.change = button("更改", self.choose_output, "flat")
        path.addWidget(self.change)
        bar.addWidget(self.output_panel, 1)
        self.running = QWidget()
        active = layout(self.running, vertical=True, gap=8)
        self.progress_text = label("", "detail")
        self.progress_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        active.addWidget(self.progress_text)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        active.addWidget(self.progress)
        self.running.hide()
        bar.addWidget(self.running, 1)
        self.cancel_button = button("停止导出", self.cancel, "danger")
        self.cancel_button.hide()
        bar.addWidget(self.cancel_button)
        self.run_button = button("检查并导出", self.start, "run", "run")
        bar.addWidget(self.run_button)
        self.sources.gallery.clicked.connect(self.show_examples)
        self.sources.changed.connect(self.sources_changed)
        self.sources_changed()
        self.show_page(self.STUDIO)
        self.shortcut = QShortcut(QKeySequence("Ctrl+N"), self, self.studio.new_chat)
        try:
            if load_company:
                self.details.load(read_profile(self.profile))
        except (OSError, ValueError):
            self.subtitle.setText("已保存的公司资料无法读取，请重新填写。")
        self.details.remember.toggled.connect(self.remember_changed)
        QTimer.singleShot(0, self.update_folder)

    def replace_page(self, index, page):
        placeholder = self.pages.widget(index)
        self.pages.removeWidget(placeholder)
        placeholder.deleteLater()
        self.pages.insertWidget(index, page)

    def update_network(self, status=None):
        if status is not None:
            self.api_status = status if status.startswith("API") else ""
        model = self.studio.config
        state = ("本机模型" if model.local else "外部模型") if model else ""
        caption = " · ".join(filter(None, (state, self.api_status))) or "本机文件"
        self.network_label.setToolTip(caption)
        self.network_label.setText(state + " · API" if state and self.api_status else caption)
        if model and not model.local:
            self.network_icon.setPixmap(icon("settings", "#F9D294").pixmap(16, 16))
        else:
            self.network_icon.setPixmap(icon("lock", "#85CAB5").pixmap(16, 16))

    def show_page(self, index):
        if (self.jobs.active and index != 0) or (self.studio.busy and index != self.STUDIO):
            return
        if index == 3 and self.cabinet is None:
            from drawing.ui.cabinet_page import CabinetPage

            self.cabinet = CabinetPage(self)
            self.replace_page(3, self.cabinet)
        if index == 4 and self.naming is None:
            from drawing.ui.name_page import NamePage

            self.naming = NamePage(self)
            self.replace_page(4, self.naming)
        if index == 5 and self.offers is None:
            from drawing.ui.offer_page import OfferPage

            self.offers = OfferPage(self)
            self.replace_page(5, self.offers)
        if index == 6 and self.comparison is None:
            from drawing.ui.compare_page import ComparePage

            self.comparison = ComparePage(self)
            self.replace_page(6, self.comparison)
        if index == 7 and self.wood is None:
            from drawing.ui.wood_page import WoodPage

            self.wood = WoodPage(self)
            self.replace_page(7, self.wood)
        if index == 8 and self.correction is None:
            from drawing.ui.correction_page import CorrectionPage

            self.correction = CorrectionPage(self)
            self.replace_page(8, self.correction)
        self.pages.setCurrentIndex(index)
        if index == 7:
            QTimer.singleShot(0, self.wood.update_path)
        chat = index == self.STUDIO
        self.nav[0 if index in (3, 7, 8, self.STUDIO) else 1].setChecked(True)
        self.studio.shelf.setVisible(chat)
        self.export_space.setVisible(not chat)
        if chat:
            QTimer.singleShot(0, self.studio.composer.prompt.setFocus)
        if index == 0:
            self.active_settings.setText(self.settings.summary())
            QTimer.singleShot(0, self.update_folder)

    def open_offer(self):
        self.show_page(5)
        self.offers.current()

    def resume_review(self, selected=None):
        from desktop_models import Project, Result
        from drawing.scans.drafts import load_session
        from drawing.ui.scan_review import show_review

        if isinstance(selected, str | Path):
            path = Path(selected)
        else:
            name, _ = QFileDialog.getOpenFileName(
                self,
                "选择扫描复核文件夹中的进度或原始记录",
                str(self.output),
                "扫描复核记录 (复核进度_*.json review.json)",
            )
            if not name:
                return
            path = Path(name)
        try:
            session = load_session(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法恢复扫描复核", str(exc))
            return
        answer = QMessageBox.question(
            self,
            "继续扫描复核",
            f"已读取 {len(session.rows)} 条明细。保存的进度不包含抬头和价格。\n本次另存 Excel 时使用当前工作台的公司、客户和报价设置吗？\n选择「否」则留空资料和单价。",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.No,
        )
        if answer == QMessageBox.Cancel:
            return
        try:
            project = self.settings.project(self.details) if answer == QMessageBox.Yes else Project()
        except ValueError as exc:
            QMessageBox.warning(self, "请检查设置", str(exc))
            return
        result = Result(session.source, "", {}, folder=str(session.review.directory.parent))
        show_review(self, result, project, session)

    def show_examples(self):
        from drawing.ui.examples import launch

        launch(self)

    def open_cabinet(self, result):
        if result is not None:
            self.show_page(3)
            self.cabinet.use_result(result, getattr(self.results, "project", None))

    def update_folder(self):
        text = str(self.output)
        self.directory.setToolTip(text)
        self.directory.setText(
            QFontMetrics(self.directory.font()).elidedText(
                text, Qt.ElideMiddle, max(65, self.directory.width() - 4)
            )
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "directory"):
            compact = self.height() < 665
            self.nav_layout.setContentsMargins(*((10, 11, 10, 8) if compact else (15, 25, 15, 20)))
            self.nav_layout.setSpacing(3 if compact else 6)
            for control in self.nav:
                control.setFixedHeight(38 if compact else 46)
            self.sidebar.setFixedWidth(169 if self.width() < 1050 else 215)
            self.studio.history_title.setVisible(self.height() >= 510)
            self.active_settings.setVisible(self.width() >= 1040)
            self.sources.picture.setVisible(self.width() >= 880)
            self.results.set_compact(self.height() < 590)
            QTimer.singleShot(0, self.update_folder)

    def scan_input(self):
        if self.jobs.active:
            return
        from drawing.ui.scanner import scan_documents

        scan_documents(self)

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(
            self, "选择输出目录", str(self.output if self.output.exists() else self.output.parent)
        )
        if path:
            self.output = Path(path)
            self.update_folder()

    def remember_changed(self, enabled):
        if not enabled:
            try:
                self.profile.unlink(missing_ok=True)
            except OSError as exc:
                QMessageBox.warning(self, "无法清除公司资料", str(exc))

    def sources_changed(self):
        count = len(self.sources.files)
        self.run_button.setEnabled(bool(count))
        self.run_button.setText(f"检查并导出  ({count})" if count > 1 else "检查并导出")
        self.subtitle.setText(
            "本批次所有文件使用同一份抬头资料。不同客户请分批导出。"
            if count > 1
            else "选择图纸，导出 Excel。公司和客户资料可留空，导出前会检查版本、尺寸与数量。"
        )
        QTimer.singleShot(0, self.update_folder)

    def dragEnterEvent(self, event):
        if not self.jobs.active and event.mimeData().hasUrls():
            if self.pages.currentIndex() == self.STUDIO:
                if not self.studio.busy and all(url.isLocalFile() for url in event.mimeData().urls()):
                    event.acceptProposedAction()
                return
            event.acceptProposedAction()
            if self.pages.currentIndex() in (3, 4, 5, 6, 7, 8):
                return
            self.show_page(0)
            self.zone_over(True)

    def dragLeaveEvent(self, event):
        self.zone_over(False)

    def zone_over(self, value):
        drop = self.sources.zone
        drop.setProperty("over", value)
        drop.style().unpolish(drop)
        drop.style().polish(drop)

    def dropEvent(self, event):
        self.zone_over(False)
        if not self.jobs.active and not self.studio.busy:
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if (
                len(paths) == 1
                and Path(paths[0]).parent.name == "扫描复核"
                and paths[0].lower().endswith(".json")
            ):
                self.resume_review(paths[0])
            elif self.pages.currentIndex() == self.STUDIO and paths and not (
                len(paths) == 1 and Path(paths[0]).suffix.lower() == ".docx"
            ):
                if len(paths) == 1 and Path(paths[0]).suffix.lower() == ".json":
                    self.studio.notify("对话不接收 JSON。导入需求书请从「更多工具」打开「全屋出图」。")
                elif self.studio.attach(paths):
                    event.acceptProposedAction()
                return
            elif paths and self.pages.currentIndex() == 8:
                self.correction.dropEvent(event)
            elif paths and (
                self.pages.currentIndex() == 7 or len(paths) == 1 and Path(paths[0]).suffix.lower() == ".docx"
            ):
                self.show_page(7)
                self.wood.drop_files(paths)
            elif paths and self.pages.currentIndex() == 6:
                self.comparison.drop_files(paths)
            elif paths and self.pages.currentIndex() == 5:
                if len(paths) == 1 and Path(paths[0]).suffix.casefold() == ".xlsx":
                    self.offers.load_path(Path(paths[0]))
                else:
                    QMessageBox.information(self, "请核对报价表", "请拖入一份软件生成的 XLSX 报价工作簿。")
            elif paths and self.pages.currentIndex() == 4:
                self.naming.drop_files(paths)
            elif paths and self.pages.currentIndex() == 3:
                self.cabinet.load_path(paths[0])
            else:
                self.sources.add_paths(paths)
            event.acceptProposedAction()

    def start(self):
        if self.jobs.active or self.studio.busy or not self.sources.files:
            return
        self.show_page(0)
        try:
            project = self.settings.project(self.details)
        except ValueError as exc:
            self.show_page(0 if "标志" in str(exc) else 2)
            QMessageBox.warning(self, "请检查填写内容", str(exc))
            return
        try:
            self.output.mkdir(exist_ok=True, parents=True)
        except OSError as exc:
            QMessageBox.warning(self, "无法使用这个输出目录", f"请点击「更改」选择可写入的位置。\n{exc}")
            return
        if self.details.remember.isChecked():
            try:
                save_profile(self.profile, project)
            except OSError as exc:
                QMessageBox.warning(self, "无法记住公司资料", f"仍可本次使用。{exc}")
        self.finished = []
        self.set_busy(True)
        self.work_scroll.verticalScrollBar().setValue(0)
        for i in range(len(self.sources.files)):
            self.sources.status(i, "排队中")
        self.results.project = project
        self.jobs.start(self.sources.files, self.output, project)

    def set_busy(self, state):
        self.sources.lock(state)
        self.details.setEnabled(not state)
        self.options.setEnabled(not state)
        self.scanner.setEnabled(not state)
        self.nav[0].setEnabled(not state)
        self.tools.setEnabled(not state)
        for widget in (self.run_button, self.output_panel):
            widget.setVisible(not state)
        for widget in (self.running, self.cancel_button):
            widget.setVisible(state)
        if state:
            self.elapsed.start()
        else:
            self.elapsed.stop()
            QTimer.singleShot(0, self.update_folder)

    def started(self, i):
        self.started_at = time.monotonic()
        self.sources.status(i, "检查中", GREEN)
        self.stage_changed("准备处理")

    def stage_changed(self, value):
        self.message = value
        self.tick()

    def tick(self):
        elapsed = int(time.monotonic() - self.started_at)
        caption = (
            f"{self.jobs.index + 1} / {len(self.sources.files)}     {self.message}     ·     {elapsed} 秒"
        )
        self.progress_text.setText(caption)

    def file_done(self, index, outcome):
        path = self.sources.files[index]
        title = path.name if path else DEMO_NAME
        if isinstance(outcome, str):
            self.sources.status(index, "未完成", "#B63B31")
        else:
            self.sources.status(index, "已导出", GREEN)
        self.finished.append((title, outcome))

    def batch_done(self, cancelled):
        self.set_busy(False)
        errors = sum(isinstance(v, str) for _, v in self.finished)
        warnings = []
        if cancelled:
            warnings.append("已停止，已完成的文件仍然保留。")
            for i in range(len(self.finished), len(self.sources.files)):
                self.sources.status(i, "已停止")
        if errors:
            warnings.append(f"{errors} 个文件未导出，请在上方文件列表中选择失败项查看原因。")
        self.results.set_results(self.finished, "  ".join(warnings))
        if self.finished:
            self.show_page(1)
        elif cancelled:
            self.subtitle.setText("已停止本次导出，可修改资料后重试。")

    def cancel(self):
        if (
            self.jobs.active
            and QMessageBox.question(
                self,
                "停止本次导出",
                "停止当前文件并跳过后续文件？已完成的文件会保留。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            self.jobs.cancel()

    def closeEvent(self, event):
        if not self.studio.close_requested():
            event.ignore()
            return
        if self.jobs.active:
            self.cancel()
        if self.jobs.active:
            event.ignore()
            return
        if self.wood and not self.wood.confirm_replace():
            event.ignore()
            return
        if self.correction:
            if self.correction.job or not self.correction.can_reset():
                event.ignore()
                return
            self.correction.remote.stop()
        if self.wood:
            self.wood.ai_review.client.stop()
        if self.naming:
            self.naming.stop()
        if self.cabinet:
            self.cabinet.reader.stop()
        if self.offers:
            self.offers.reader.stop()
        if self.comparison:
            self.comparison.reader.stop()
        self.settings.api.stop()
        self.studio.config = None
        event.accept()


def make_app(argv=None):
    app = QApplication(argv if argv is not None else [])
    app.setApplicationName("CAD-Export")
    app.setOrganizationName("light675")
    app.setApplicationDisplayName(APP_TITLE)
    app.translator = QTranslator(app)
    if app.translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(app.translator)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE + STUDIO_STYLE)
    app.setWindowIcon(app_icon())
    return app


def self_test(app, args):
    """在全新的目录中走完界面、子进程和工作簿流程。拒绝覆盖已有目录或读取已存资料。"""
    if not args:
        return 2
    root = Path(args[0]).absolute()
    try:
        root.mkdir(parents=True, exist_ok=False)
    except OSError:
        return 2
    window = Window(root / "导出结果", root / "company.json", load_company=False)
    window.show_page(0)
    window.setAttribute(Qt.WA_DontShowOnScreen)
    window.show()
    if args[1:]:
        window.sources.append([Path(p).absolute() for p in args[1:]])
    else:
        window.sources.sample.click()
        window.details.edits["company"].setText("示例定制家居")
        window.details.edits["project"].setText("客厅柜")
        window.details.edits["customer"].setText("样例客户")
        window.settings.prices["平方"].setText("108.25")
        logo = root / "示例标志.png"
        if not brand(180).save(str(logo)):
            return 2
        window.details.set_logo(str(logo))

    def completed(cancelled):
        try:
            report = []
            for name, result in window.finished:
                if isinstance(result, str):
                    report.append({"file": name, "error": result})
                else:
                    book = Path(result.folder) / result.workbook
                    report.append({"file": name, "book": str(book.relative_to(root)), **result.counts})
            (root / "report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            ok = (
                not cancelled
                and len(report) == len(window.sources.files)
                and all("book" in item and (root / item["book"]).is_file() for item in report)
            )
            if not args[1:]:
                ok = (
                    ok
                    and report[0]["total"] == 8
                    and report[0]["high"] == 1
                    and report[0]["pending"] == 5
                    and report[0].get("subtotal_cents") == 17937
                    and window.pages.currentIndex() == 1
                    and window.results.model.rowCount() == 5
                )
            app.exit(0 if ok else 1)
        except Exception:
            app.exit(2)

    # batch_done 已经先连接，因此同时验证结果页能接收完成的批次。
    window.jobs.finished.connect(completed)
    QTimer.singleShot(0, window.run_button.click)
    return app.exec()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["--serve"]:
        from drawing.api.__main__ import serve

        return serve(args[1:])
    app = make_app()
    if args[:1] == ["--feature-test"]:
        from drawing.diagnostics import run

        return run(app, Window, args[1]) if len(args) == 2 else 2
    if args[:1] == ["--self-test"]:
        return self_test(app, args[1:])
    window = Window()
    if args:
        window.show_page(0)
    window.show()
    if args:
        QTimer.singleShot(0, lambda: window.sources.add_paths(args))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
