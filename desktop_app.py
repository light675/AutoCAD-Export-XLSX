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
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QWidget,
)

from desktop_forms import Details, Settings, Sources
from desktop_jobs import Jobs
from desktop_models import APP_TITLE, DEMO_NAME, VERSION, read_profile, save_profile
from desktop_results import Results
from desktop_style import STYLE, button, frame, label, layout, scroll_panel
from desktop_visuals import GREEN, MUTED, app_icon, brand, icon


def app_folder():
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def help_dialog(owner):
    view = QDialog(owner)
    view.setWindowTitle("使用说明")
    view.resize(660, 580)
    panel = layout(view, vertical=True, margin=22, gap=14)
    panel.addWidget(label(f"{APP_TITLE}    {VERSION}", "h2"))
    browser = QTextBrowser()
    browser.setOpenExternalLinks(True)
    browser.setHtml("""
        <h3>第一次使用</h3>
        <p>点击「试用 DXF」再点「检查并导出」，即可生成样例图和对应工作簿。「更多样例」可试用扫描件、三维检查和智能补名，或打开全部练习文件。正式使用时移除样例再添加自己的文件。</p>
        <p>支持 DXF、下料 CSV 或 XLSX、PDF 和扫描图片。DWG 需本机安装 AutoCAD Core Console 或 ODA File Converter，仅对可信图纸的临时副本执行转换。DWF 和 DWFx 请从原始 CAD 源图另存为 DXF 或 PDF。转曲文字可以先输出为高清 PDF，再使用离线 OCR。</p>
<p>Excel 默认识别明细表。多张明细可在「导出设置」填写工作表名。重新导入软件生成的报价表时，按行号配对台账，公式、运费和折扣需重新核对。</p>
        <p>扫描件只生成待核明细。在核查结果中点击「对照原图」，可修正名称、尺寸和数量并保存复核版。漏读时点「框选重读」拖出完整一行。点击「保存进度」后，可从「核查结果」的「继续复核」重新打开进度文件。原图和初次导出的文件保持不变。</p>
        <h3>填写资料和价格</h3>
        <p>公司与客户资料选填，本次填写内容用于同批所有文件。不同客户请分批导出。客户名称留空时读取图纸标注。
        「记住公司资料」只在本机保存公司栏和标志路径，取消勾选即可删除。请妥善保管生成的文件。</p>
        <p>在「导出设置」填写报价标题、默认单价或板材限制。初次请先试用默认图层。若图框无法识别，可输入实际图层名称再试。</p>
        <h3>如何核对</h3>
        <p>检查顺序建议为客户与版本、规格和数量、单价。问题数与待核明细行数是两种统计，一条问题可能对应多行。
        对照图纸的布局、坐标和句柄检查来源。部分标注只有图框位置。双击带有板件编号的问题可筛选同编号明细。</p>
        <p>二项尺寸核对页保留只写了两项尺寸的图纸标注，不进入报价。产品小计是导出时的计入金额，不含附加费，缺价时不显示小计。</p>
        <p>在 Excel 或 WPS 打开工作簿计算公式。报价页 M 列可改为计入、待核或排除，只有计入行参与合计。
        分类单价页可批量填价，报价页 J 列可单独改价。漏价时显示待补全。无板件时会整理可识别的目录、材料和文字。</p>
        <p>点「打开目录」可找回文件。新导出会自动编号，保留原图和已填价格。关闭软件后可在输出目录重新打开工作簿。</p>
        <h3>柜体三维检查</h3>
        <p>在「三维柜体」可按尺寸建柜、导入三维 DWG、DXF 或板件坐标表。点击「保存模型」可取得 CSV 或 JSON 模板。选中问题高亮相应的板件，双击板件可编辑尺寸、位置和铰链方向。</p>
        <p>二维下料表若有整柜外廓，可从核查结果进入推演，先确认三项尺寸顺序。推演只检查当前假设。三维几何检查不替代承载力、五金和安装安全验算。</p>
        <h3>在已有表格中补名称</h3>
        <p>切换到「智能补名」，选择待补 CSV 或 XLSX。可另选一份 DWG、DXF 或已命名表格作为参考，或用上次导出作参考。分析后勾选要采纳的行，也能双击名称手改。另存副本时只写入原本缺名的单元格。</p>
        <p>AI 辅助是可选功能。兼容 Chat Completions 接口，点击发送前可预览数据。程序只发出匿名行号、尺寸、数量和词表内的关键词。密钥仅在当前打开期间使用，AI 建议需要逐条采纳。</p>
        <h3>本机 API</h3>
<p>在「导出设置」最下方启动开发者接口。只接受本机程序持令牌访问。接口不会自动访问模型，退出时服务关闭。操作示例见软件包内 API 指南。</p>
        <h3>开源与许可</h3>
        <p>原作者 light675 · <a href="https://github.com/light675/AutoCAD-Export-XLSX">项目主页</a> · Apache License 2.0。
        分发二次开发版本时须保留适用的原作者署名，详见 LICENSE 和 NOTICE。</p>
        <p>界面动态使用 Qt、PySide6 和 Shiboken（LGPL v3）。允许替换兼容版本并为调试修改而进行逆向工程。
        发行包附带第三方许可及相应源代码获取方式。</p>
    """)
    panel.addWidget(browser, 1)
    panel.addWidget(button("知道了", view.accept, "primary"), 0, Qt.AlignRight)
    view.exec()


class Window(QMainWindow):
    def __init__(self, output=None, profile=None, *, load_company=True):
        super().__init__()
        self.setWindowTitle(APP_TITLE + "  ·  智能图纸解析")
        self.setMinimumSize(790, 420)
        self.setAcceptDrops(True)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1190, screen.width() - 40), min(820, screen.height() - 48))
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
        self.sidebar.setFixedWidth(194)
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
        brand_text.addWidget(label("CAD · OCR · 3D", "brandSub"))
        logo.addLayout(brand_text)
        logo.addStretch()
        nav.addLayout(logo)
        nav.addSpacing(15)
        self.group = QButtonGroup(self)
        self.nav = []
        for i, (title, glyph) in enumerate(
            [
                ("导出工作台", "home"),
                ("核查结果", "checks"),
                ("导出设置", "settings"),
                ("三维柜体", "cube"),
                ("智能补名", "rename"),
                ("客户报价", "sheet"),
                ("版本对照", "compare"),
                ("全屋出图", "house"),
                ("DXF 校订", "rename"),
            ]
        ):
            item = button(
                "  " + title, lambda checked=False, i=i: self.show_page(i), "nav", glyph, color="#CEEEE6"
            )
            item.setCheckable(True)
            self.group.addButton(item, i)
            self.nav.append(item)
            if i != 2:
                nav.addWidget(item)
        nav.addWidget(self.nav[2])
        nav.addStretch()
        self.help_button = button("  使用说明", lambda: help_dialog(self), "nav", "help", color="#C2DBD6")
        nav.addWidget(self.help_button)
        line = frame("line")
        line.setStyleSheet("background:#345B56;")
        nav.addWidget(line)
        status = layout(margin=(11, 12, 0, 0), gap=7)
        lock = label()
        lock.setPixmap(icon("lock", "#85CAB5").pixmap(16, 16))
        status.addWidget(lock)
        self.network_label = label("默认离线处理", "navSmall")
        status.addWidget(self.network_label)
        status.addStretch()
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
        heading.addWidget(label("导出工作台", "heading"))
        heading.addStretch()
        self.active_settings = label("", "small")
        heading.addWidget(self.active_settings)
        heading.addSpacing(5)
        self.options = button("导出设置", lambda: self.show_page(2), "flat", "settings")
        heading.addWidget(self.options)
        body.addLayout(heading)
        self.subtitle = label("添加图纸并填写抬头信息，导出时自动检查版本、尺寸与数量。", "note", wrap=True)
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
        self.settings.api.changed.connect(self.network_label.setText)
        self.cabinet = None
        self.naming = None
        self.offers = None
        self.comparison = None
        self.wood = None
        self.correction = None
        for page in [work, self.results, self.settings.page, *(QWidget() for _ in range(len(self.nav) - 3))]:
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
        self.show_page(0)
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

    def show_page(self, index):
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
        self.nav[index].setChecked(True)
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

        if isinstance(selected, (str, Path)):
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
            for control in (*self.nav, self.help_button):
                control.setStyleSheet(
                    "min-height:25px"
                    if self.height() < 475
                    else "min-height:31px"
                    if self.height() < 530
                    else "min-height:36px"
                    if compact
                    else ""
                )
            self.sidebar.setFixedWidth(166 if self.width() < 1050 else 194)
            self.active_settings.setVisible(self.width() >= 950)
            self.sources.picture.setVisible(self.width() >= 880)
            self.results.set_compact(self.height() < 590)
            QTimer.singleShot(0, self.update_folder)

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
            else "添加图纸并填写抬头信息，导出时自动检查版本、尺寸与数量。"
        )
        QTimer.singleShot(0, self.update_folder)

    def dragEnterEvent(self, event):
        if not self.jobs.active and event.mimeData().hasUrls():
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
        if not self.jobs.active:
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if (
                len(paths) == 1
                and Path(paths[0]).parent.name == "扫描复核"
                and paths[0].lower().endswith(".json")
            ):
                self.resume_review(paths[0])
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
        if self.jobs.active or not self.sources.files:
            return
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
        for item in self.nav[1:]:
            item.setEnabled(not state)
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
    app.setStyleSheet(STYLE)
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
    window.show()
    if args:
        QTimer.singleShot(0, lambda: window.sources.add_paths(args))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
