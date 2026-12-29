# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""双入口桌面中的设计对话。交互线程只处理输入与呈现，出图及模型调用在工作线程内。"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QWidget,
)

from desktop_style import button, frame, label, layout
from desktop_visuals import icon
from drawing.assistant.approval import approve_design
from drawing.assistant.demo import MATERIALS, REFERENCE, REQUEST, create_example
from drawing.assistant.session import MODES, Request, run_design
from drawing.mcp.workspace import Workspace, _ordinary

from .studio_controls import Composer, Welcome, centered
from .studio_dialogs import Approval, Consent, ModelSettings, is_deepseek, open_local
from .studio_files import FORMATS, Attachments, Conversation, Turn
from .studio_result import ResultCard, request_row


def error_text(exc, root=None):
    if isinstance(exc, OSError):
        return "无法读写文件。请检查项目文件夹是否可用、是否有权限，以及文件是否被其他软件占用。"
    text = re.sub(r"^Error executing tool [a-z_]+:\s*", "", str(exc))
    if root:
        text = text.replace(str(root), "项目目录")
    return text[:380]


class Task(QThread):
    progress = Signal(str)

    def __init__(self, parent, operation, root):
        super().__init__(parent)
        self.operation = operation
        self.root = root
        self.data = None
        self.error = ""

    def run(self):
        try:
            self.data = self.operation(self.progress.emit, self.isInterruptionRequested)
        except ValueError as exc:
            self.error = error_text(exc, self.root)
        except (OSError, TimeoutError):
            self.error = "文件或服务暂时不可用。请检查项目目录的读写权限和连接状态。"
        except Exception:
            self.error = "本次处理意外中断。请先检查成果目录，再核对输入文件和本机组件。"
        finally:
            self.operation = None


class Studio(QWidget):
    network_changed = Signal()

    def __init__(self, window):
        super().__init__()
        self.setObjectName("studio")
        self.window = window
        self.config = None
        self.chat = Conversation()
        self.chats = [self.chat]
        self.worker = None
        self.pending = None
        self.approving = None
        self.loading = False
        self.cards = []
        self.shelf = QWidget()
        shelf = layout(self.shelf, vertical=True, gap=10)
        self.new = button("  新对话", self.new_chat, "newChat", "plus", color="#BDE4DA")
        self.new.setToolTip("开始一段新对话   Ctrl + N")
        shelf.addWidget(self.new)
        shelf.addSpacing(8)
        self.history_title = label("  最近对话", "historyHeader")
        self.history_title.setToolTip("仅保留在当前窗口，关闭后清空")
        shelf.addWidget(self.history_title)
        self.history = QListWidget()
        self.history.setObjectName("history")
        self.history.setAccessibleName("当前窗口的最近对话")
        self.history.setMinimumWidth(0)
        self.history.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history.setTextElideMode(Qt.ElideRight)
        self.history.currentRowChanged.connect(self.switch)
        self.history.setContextMenuPolicy(Qt.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self.history_menu)
        shelf.addWidget(self.history, 1)
        self.history_empty = label("  暂无对话", "historyEmpty")
        shelf.insertWidget(3, self.history_empty)
        outer = layout(self, vertical=True, gap=0)
        self.header = frame("studioTop")
        top = layout(self.header, margin=(17, 12, 18, 12), gap=5)
        self.project = button("选择项目", style="studioAction", glyph="folder")
        self.project.setMinimumWidth(105)
        self.project_menu = QMenu(self.project)
        self.project_menu.addAction("选择项目文件夹…", self.choose_project)
        self.project_menu.addAction("打开当前目录", self.open_project)
        self.project_menu.addAction("查看项目成果", self.open_output)
        self.project_menu.addSeparator()
        self.project_menu.addAction("清除项目和附件", self.reset_files)
        self.project.setMenu(self.project_menu)
        top.addWidget(self.project)
        top.addStretch()
        self.library = button("知识库", self.knowledge, "studioAction", "library")
        self.model = button("本机处理", self.model_dialog, "compactAction", "settings")
        self.model.setToolTip("选择本机模式、DeepSeek 或兼容模型")
        top.addWidget(self.library)
        top.addSpacing(7)
        top.addWidget(self.model)
        outer.addWidget(self.header)
        self.stage = QStackedWidget()
        self.welcome = Welcome(self)
        self.stage.addWidget(self.welcome)
        self.feed = QScrollArea()
        self.feed.setObjectName("dialogue")
        self.feed.setWidgetResizable(True)
        self.feed.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.feed.setMinimumHeight(50)
        self.stage.addWidget(self.feed)
        outer.addWidget(self.stage, 1)
        self.bottom = QWidget()
        self.lower = layout(self.bottom, vertical=True, gap=9, margin=(25, 5, 25, 18))
        self.notice = label("", "statusAlert", wrap=True)
        self.notice.hide()
        self.lower.addWidget(centered(self.notice))
        self.composer = Composer(self)
        self.lower.addWidget(centered(self.composer))
        self.hint = label("", "small", wrap=True)
        self.hint.setAlignment(Qt.AlignCenter)
        self.lower.addWidget(self.hint)
        outer.addWidget(self.bottom)
        self.refresh()

    @property
    def busy(self):
        return self.worker is not None

    def notify(self, message="", *, progress=False):
        self.notice.setObjectName("statusLight" if progress else "statusAlert")
        self.notice.style().unpolish(self.notice)
        self.notice.style().polish(self.notice)
        self.notice.setText(message)
        self.notice.setVisible(bool(message))
        self.notice.parentWidget().setVisible(bool(message))

    def history_menu(self, point):
        if self.busy or self.history.itemAt(point) is None:
            return
        index = self.history.row(self.history.itemAt(point))
        chat = self.listed[index]
        menu = QMenu(self)
        rename = menu.addAction("重命名对话")
        remove = menu.addAction("移除对话，保留文件")
        action = menu.exec(self.history.viewport().mapToGlobal(point))
        if action == rename:
            name, ok = QInputDialog.getText(self, "重命名对话", "对话名称", text=chat.title)
            if ok and name.strip():
                chat.name = name.strip()[:60]
                self.refresh_history()
        elif action == remove:
            self.chats = [c for c in self.chats if c is not chat] or [Conversation()]
            if self.chat is chat:
                self.chat = self.chats[0]
            self.refresh()
        menu.deleteLater()

    def refresh_history(self):
        self.history.blockSignals(True)
        self.history.clear()
        self.listed = [c for c in self.chats if c.turns or c.draft or c.files.root]
        for i, conversation in enumerate(self.listed):
            item = QListWidgetItem(icon("chat", "#A4CDC2"), conversation.title)
            context = conversation.turns[0].files if conversation.turns else conversation.files
            item.setToolTip("\n".join(filter(None, (conversation.title, context.title(), context.materials))))
            self.history.addItem(item)
            if conversation is self.chat:
                self.history.setCurrentRow(i)
        self.history_empty.setVisible(not self.listed)
        self.history.blockSignals(False)

    def switch(self, index):
        if self.busy or not 0 <= index < len(self.listed):
            return
        target = self.listed[index]
        if target is self.chat:
            return
        self.chat = target
        self.refresh()

    def new_chat(self):
        if self.busy or self.window.jobs.active:
            return
        self.window.show_page(self.window.STUDIO)
        self.chats = [c for c in self.chats if c.draft or c.turns or c.files.root]
        self.chat = Conversation()
        self.chats.insert(0, self.chat)
        self.chats = self.chats[:20]
        self.refresh()
        self.composer.prompt.setFocus()

    def update_title(self):
        name = self.chat.files.root.name if self.chat.files.root else "选择项目"
        if name.startswith("玄关练习_") and len(name) == 29:
            name = "玄关练习"
        metrics = QFontMetrics(self.project.font())
        text = metrics.elidedText(name, Qt.ElideMiddle, max(90, min(325, self.width() - 370)))
        self.project.setText(text.replace("&", "&&") + "   ﹀")
        self.project.setToolTip(str(self.chat.files.root or "可直接拖入图纸，自动使用所在目录"))
        self.model.setText(
            "本机处理" if not self.config else "DeepSeek" if is_deepseek(self.config) else "兼容模型"
        )
        self.hint.setText(
            "本次只在本机处理，生成的图纸另存为新文件。"
            if not self.config
            else "发送前可核对资料范围。图片需单独允许，校样确认仅在本机完成。"
        )
        self.network_changed.emit()

    def refresh(self, message=""):
        self.loading = True
        self.composer.fill(self.chat)
        self.welcome.mode(self.chat.mode)
        self.update_title()
        self.refresh_history()
        self.rebuild_feed()
        self.notify(message)
        self.loading = False
        self.set_compact()
        self.update_send()

    def rebuild_feed(self):
        self.cards = []
        panel = QWidget()
        panel.setObjectName("studio")
        body = layout(panel, vertical=True, margin=(26, 21, 26, 15), gap=13)
        for turn in self.chat.turns:
            body.addWidget(centered(request_row(turn)))
            card = ResultCard(self, turn, current=not self.busy and turn is self.chat.turns[-1])
            self.cards.append(card)
            body.addWidget(centered(card))
        if self.pending:
            body.addWidget(centered(request_row(self.pending)))
        body.addStretch()
        previous = self.feed.takeWidget()
        if previous is not None:
            previous.hide()
            previous.deleteLater()
        self.feed.setWidget(panel)
        self.stage.setCurrentIndex(1 if self.chat.turns or self.pending else 0)
        QTimer.singleShot(0, self.scroll_latest)
        QTimer.singleShot(70, self.scroll_latest)

    def scroll_latest(self):
        if self.pending:
            scroll = self.feed.verticalScrollBar()
            scroll.setValue(scroll.maximum())
        elif self.cards:
            scroll = self.feed.verticalScrollBar()
            point = self.cards[-1].mapTo(self.feed.widget(), self.cards[-1].rect().topLeft())
            scroll.setValue(min(scroll.maximum(), max(0, point.y() - 74)))

    def changed(self):
        if not self.loading:
            self.chat.draft = self.composer.prompt.toPlainText()
            if not self.chat.turns:
                self.refresh_history()
            self.notify()
            self.update_send()

    def change_owner(self):
        if not self.loading:
            self.chat.owner = self.composer.owner.currentData() or ""
            self.update_send()

    def preferences_changed(self, enabled):
        if not self.loading:
            self.chat.preferences = enabled
            self.update_send()

    def update_send(self):
        can_send = bool(self.chat.compose()) and (
            not self.chat.owners or bool(self.chat.owner) or bool(self.chat.draft.strip())
        )
        self.composer.send.setEnabled(not self.approving and (self.busy or can_send))
        if self.cards and self.cards[-1].approve:
            turn = self.cards[-1].turn
            valid = (
                not self.busy
                and not self.chat.draft.strip()
                and self.chat.files == turn.files
                and self.chat.mode == turn.mode
                and turn.can_approve
                and self.chat.preferences == turn.preferences
                and not turn.outdated
            )
            self.cards[-1].approve.setEnabled(valid)
            self.cards[-1].approve.setToolTip("" if valid else "资料或当前要求已变化，请重新试画。")

    def set_compact(self):
        if not hasattr(self, "composer"):
            return
        height = self.height()
        self.welcome.compact(height)
        self.hint.setVisible(height >= 570)
        self.lower.setContentsMargins(
            16 if self.width() < 680 else 24, 0, 16 if self.width() < 680 else 24, 12 if height < 610 else 20
        )
        self.composer.prompt.setFixedHeight(
            49 if height < 530 else 65 if self.chat.turns or height < 670 else 90
        )
        self.composer.body.setSpacing(4 if height < 560 else 8)
        self.composer.body.setContentsMargins(14, 8 if height < 560 else 13, 14, 8 if height < 560 else 11)
        self.update_title()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_compact()

    def set_mode(self, mode):
        if self.busy or mode not in MODES or mode == self.chat.mode:
            return
        self.chat.mode = mode
        self.chat.clear_context()
        self.refresh()
        self.composer.prompt.setFocus()

    def choose_project(self):
        if self.busy:
            return False
        initial = self.chat.files.root or self.window.output
        value = QFileDialog.getExistingDirectory(
            self,
            "选择本机项目文件夹",
            str(initial),
            QFileDialog.ShowDirsOnly | QFileDialog.DontResolveSymlinks,
        )
        if not value:
            return False
        try:
            root = Workspace(Path(value)).root
            if root != self.chat.files.root:
                self.chat.change_files(Attachments(root))
                self.refresh()
            return True
        except (ValueError, OSError) as exc:
            self.notify(error_text(exc))
            return False

    def open_project(self):
        if self.chat.files.root or self.choose_project():
            open_local(self, lambda: Workspace(self.chat.files.root).root)

    def open_output(self):
        if self.chat.files.root or self.choose_project():
            open_local(self, lambda: Workspace(self.chat.files.root).outputs())

    def reset_files(self):
        if self.busy:
            return
        self.chat.change_files(Attachments())
        self.refresh()

    def browse(self):
        if not self.busy:
            paths, _ = QFileDialog.getOpenFileNames(
                self, "添加一张参考图和一份用料表", str(self.chat.files.root or ""), FORMATS
            )
            if paths:
                self.attach(paths)

    def confirm_copy(self, root, outside):
        names = "、".join(item.name for item in outside)
        return (
            QMessageBox.question(
                self,
                "将资料复制到当前项目？",
                f"{names} 位于其他文件夹。是否复制到项目「{root.name}」？\n{root}\n"
                "已有文件不会覆盖。以后复核的是项目内的副本，原件变化后请重新导入。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def attach(self, paths):
        if self.busy:
            return False
        try:
            previous = self.chat.files
            files = previous.choose(paths, self.confirm_copy)
            if files is previous:
                return False
            self.chat.change_files(files)
            self.refresh()
            self.composer.prompt.setFocus()
            return True
        except (OSError, ValueError) as exc:
            self.notify(error_text(exc, self.chat.files.root))
            return False

    def remove(self, key):
        if not self.busy:
            self.chat.change_files(replace(self.chat.files, **{key: ""}))
            self.refresh()

    def example(self):
        if self.busy:
            return
        if self.chat.turns or self.chat.draft or self.chat.files.source or self.chat.files.materials:
            self.new_chat()
        self.chat.draft = "画矩形 800×600"
        self.chat.mode = "draw"
        self.refresh()
        self.composer.prompt.setFocus()

    def demo(self):
        if self.busy:
            return
        try:
            root = create_example(self._home())
        except (OSError, ValueError) as exc:
            self.notify("未能创建练习。请在「DXF 导出」中选择可写的输出目录。" + error_text(exc))
            return
        if self.chat.turns or self.chat.draft or self.chat.files.root:
            self.new_chat()
        self.chat.mode = "draw"
        self.chat.files = Attachments(root, REFERENCE, MATERIALS)
        self.chat.draft = REQUEST
        self.refresh()
        self.notify("已准备好虚构的玄关立面和用料表。可以直接发送，也可以先改改要求。", progress=True)

    def _home(self):
        base = self.window.output.absolute()
        if base == base.parent or ".." in base.parts or str(base).startswith(("\\\\", "//")):
            raise ValueError("请先选择本机专用输出目录。")
        # 从盘符向下逐层核对，在穿过已有联接点或符号链接前停止。
        for item in (*reversed(base.parents), base):
            if not item.exists():
                item.mkdir()
            _ordinary(item, directory=True)
        project = Workspace(base).root / "绘图项目"
        project.mkdir(exist_ok=True)
        return Workspace(project).root

    def restore_context(self):
        self.chat.draft = (self.chat.context + "\n" + self.chat.draft).strip()
        self.chat.clear_context()
        self.refresh()
        self.composer.prompt.setFocus()

    def drop_context(self):
        self.chat.clear_context()
        self.refresh()

    def edit_turn(self, turn):
        if self.busy:
            return
        if self.chat.draft.strip() and self.chat.draft != turn.prompt:
            self.new_chat()
        self.chat.change_files(turn.files)
        self.chat.clear_context()
        self.chat.mode, self.chat.draft = turn.mode, turn.prompt
        self.chat.preferences = turn.preferences
        self.refresh()
        self.composer.prompt.setFocus()

    def follow_sketch(self, turn, mode):
        if self.busy:
            return
        source = turn.result.get("job", {}).get("folder") or turn.files.source
        self.chat.mode = mode
        self.chat.change_files(Attachments(turn.files.root, source))
        self.chat.clear_context()
        self.refresh()
        self.composer.prompt.setFocus()

    def knowledge(self):
        if self.busy or (not self.chat.files.root and not self.choose_project()):
            return
        try:
            from .studio_knowledge import Library

            view = Library(self, self.chat.files.root)
            view.exec()
            if view.changed:
                for chat in self.chats:
                    for turn in chat.turns:
                        if turn.files.root == self.chat.files.root and turn.can_approve:
                            current = view.book.for_design(turn.preferences)
                            turn.outdated = (current.digest if current else "") != turn.result["design"][
                                "knowledge_id"
                            ]
                self.update_send()
                if self.cards and self.cards[-1].turn.outdated:
                    self.notify("已采用的做法有变化。请点「编辑要求」重新试画，再确认新校样。")
                else:
                    self.notify("已更新项目知识。新采用的做法会在下次核对资料时生效。", progress=True)
            view.deleteLater()
        except (ValueError, OSError) as exc:
            self.notify(error_text(exc, self.chat.files.root))

    def model_dialog(self):
        if self.busy:
            return
        view = ModelSettings(self, self.config)
        if view.exec() == QDialog.Accepted:
            self.config = view.config
            self.update_title()
            self.notify()
        view.deleteLater()

    def submit(self):
        if self.busy:
            if not self.approving:
                self.worker.requestInterruption()
                self.composer.send.setEnabled(False)
                self.notify("正在停止。当前读写步骤结束后退出，已完成的副本会保留。", progress=True)
            return
        if self.window.jobs.active:
            return
        chat = self.chat
        text = chat.compose()
        if not text:
            self.notify("先写下你的要求，或添加要检查的图纸。")
            return
        files, config = chat.files, self.config
        try:
            request = Request(text, files.source, files.materials, chat.mode, chat.owner, chat.preferences)
            request.validate()
            dwg = files.source.lower().endswith(".dwg")
            if (
                dwg
                and QMessageBox.question(
                    self,
                    "在本机读取 DWG？",
                    "只处理可信图纸。本次将调用本机转换器读取独立副本，原图保持不变。",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            work = files.verify(chat.mode, allow_dwg=dwg) if files.root is not None else None
            if config:
                view = Consent(self, config, request)
                ok = view.exec() == QDialog.Accepted
                request = replace(request, send_preview=view.images.isChecked())
                view.deleteLater()
                if not ok:
                    return
            if work is None:
                files = replace(files, root=self._home())
                work = files.verify(chat.mode, allow_dwg=dwg)
                chat.files = files
                self.update_title()
        except (ValueError, OSError) as exc:
            self.notify(error_text(exc, files.root))
            return
        said = chat.draft.strip() or (f"先试画 {chat.owner}" if chat.owner else text)
        self.pending = Turn(files, chat.mode, said, text, chat.owner, preferences=chat.preferences)

        def operation(progress, cancelled):
            return run_design(
                work,
                request,
                config=config,
                consent=config is not None,
                progress=progress,
                cancelled=cancelled,
            )

        self.start(operation, "正在整理本次要求…")

    def approve(self, turn):
        if self.busy or not self.cards or self.cards[-1].turn is not turn or not turn.can_approve:
            return
        if not self.cards[-1].approve or not self.cards[-1].approve.isEnabled():
            return
        try:
            turn.file(proof=True)
            work = Workspace(turn.files.root, True, True, True)
        except (OSError, ValueError):
            self.notify("没有找到这份校样，请重新试画。")
            return
        dialog = Approval(self, turn)
        ok = dialog.exec() == QDialog.Accepted and dialog.submit.isEnabled()
        code, name = dialog.digits(), dialog.name.text().strip()
        dialog.code.clear()
        dialog.name.clear()
        dialog.deleteLater()
        if not ok:
            return
        self.approving = turn
        self.pending = Turn(
            turn.files, "approve", "已在本机核对校样，生成整套图并复测。", "本人确认的局部试画"
        )
        job = turn.result["job"]

        def operation(progress, cancelled):
            turn.checked_sample(current=True)
            return approve_design(
                work,
                job["folder"],
                job["brief_id"],
                reviewer=name,
                code=code,
                confirmed=True,
                progress=progress,
            )

        self.start(operation, "正在核对校样和原始资料…")

    def start(self, operation, message):
        self.worker = Task(self, operation, self.pending.files.root)
        self.worker.progress.connect(self.on_progress)
        self.worker.finished.connect(self.finished)
        self.lock(True)
        self.rebuild_feed()
        self.notify(message, progress=True)
        self.worker.start()

    def on_progress(self, message):
        if self.busy and not self.worker.isInterruptionRequested():
            self.notify(message + "…", progress=True)

    def lock(self, state):
        for control in (self.header, self.shelf, self.welcome.actions, self.window.nav[1], self.window.tools):
            control.setEnabled(not state)
        for card in self.cards:
            card.setEnabled(not state)
        self.composer.lock(state)
        self.update_send()

    def finished(self):
        worker, turn, proof = self.worker, self.pending, self.approving
        self.worker = self.pending = self.approving = None
        self.lock(False)
        worker.deleteLater()
        if worker.error or not worker.data:
            self.rebuild_feed()
            self.notify(worker.error or "没有返回结果。请检查项目目录。")
            self.update_send()
            return
        turn.result = worker.data
        if proof:
            proof.approved = True
        self.chat.append(turn)
        self.chats = [self.chat] + [c for c in self.chats if c is not self.chat]
        self.refresh()
        self.composer.prompt.setFocus()

    def close_requested(self):
        if not self.busy:
            return True
        if self.approving:
            self.notify("本机正在生成并复测整套图，请结束后再关闭窗口。", progress=True)
        else:
            self.submit()
        return False
