# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可离线检索的操作手册。按用户当前任务选择默认章节。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut, QTextCursor, QTextDocument
from PySide6.QtWidgets import QDialog, QTextBrowser, QTextEdit

from desktop_models import APP_TITLE, VERSION
from desktop_style import Choice, button, field, label, layout
from drawing.manual import GUIDES


class Manual(QDialog):
    def __init__(self, owner, folder: Path, *, packaged=None):
        super().__init__(owner)
        self.setWindowTitle("使用说明")
        screen = self.screen().availableGeometry()
        self.resize(min(850, screen.width() - 40), min(720, screen.height() - 64))
        panel = layout(self, vertical=True, margin=18, gap=12)
        top = layout()
        self.chapters = Choice()
        self.chapters.setAccessibleName("操作指南")
        self.chapters.addItems([entry.title for entry in GUIDES])
        top.addWidget(self.chapters)
        self.query = field("搜索全部指南    Ctrl + F")
        self.query.setAccessibleName("搜索全部指南")
        top.addWidget(self.query, 1)
        self.counter = label("", "small")
        top.addWidget(self.counter)
        self.before = button("上一处", lambda: self.step(-1), "flat")
        self.after = button("下一处", lambda: self.step(1), "flat")
        for control in (self.before, self.after):
            top.addWidget(control)
            control.setAutoDefault(False)
        panel.addLayout(top)
        self.page = QTextBrowser()
        self.page.setOpenLinks(False)
        self.page.anchorClicked.connect(self.follow)
        self.page.setAccessibleName("说明正文")
        panel.addWidget(self.page, 1)
        bottom = layout()
        bottom.addWidget(label(f"{APP_TITLE}  {VERSION}    /    light675", "detail"))
        bottom.addStretch()
        home = button(
            "项目主页", lambda: self.follow(QUrl("https://github.com/light675/AutoCAD-Export-XLSX")), "flat"
        )
        done = button("知道了", self.accept, "primary")
        for control in (home, done):
            control.setAutoDefault(False)
            bottom.addWidget(control)
        panel.addLayout(bottom)
        self.documents = []
        if packaged is None:
            packaged = bool(getattr(sys, "frozen", False))
        for entry in GUIDES:
            doc = QTextDocument(self)
            doc.setDefaultFont(self.page.font())
            text = entry.read(folder, packaged=packaged)
            if entry.source.endswith(".md"):
                doc.setMarkdown(text, QTextDocument.MarkdownDialectGitHub | QTextDocument.MarkdownNoHTML)
            else:
                doc.setPlainText(text)
            # Markdown 的代码块默认禁止换行，窄屏下会把长条尺寸示例截在右边。
            block = doc.begin()
            while block.isValid():
                style = block.blockFormat()
                if style.nonBreakableLines():
                    style.setNonBreakableLines(False)
                    QTextCursor(block).setBlockFormat(style)
                block = block.next()
            self.documents.append(doc)
        self.hits = []
        self.index = 0
        self.delay = QTimer(self, interval=120, singleShot=True)
        self.delay.timeout.connect(self.search)
        self.query.textChanged.connect(lambda: self.delay.start())
        self.query.returnPressed.connect(lambda: self.step(1))
        QShortcut(QKeySequence.Find, self, activated=self.focus_search)
        QShortcut(QKeySequence.FindNext, self, activated=lambda: self.step(1))
        QShortcut(QKeySequence.FindPrevious, self, activated=lambda: self.step(-1))
        self.chapters.activated.connect(self.select_chapter)
        current = owner.pages.currentIndex() if owner else 0
        chapter = 2 if current == 7 else 1 if current in (1, 3, 4, 5, 6, 8) else 0
        if current == getattr(owner, "STUDIO", None):
            chapter = next(i for i, guide in enumerate(GUIDES) if guide.source == "docs/STUDIO.md")
        self.select_chapter(chapter)

    def follow(self, url):
        if url.scheme() == "https":
            QDesktopServices.openUrl(url)
            return
        for index, guide in enumerate(GUIDES):
            if url.fileName() == Path(guide.source).name:
                self.select_chapter(index)
                return

    def focus_search(self):
        self.query.setFocus()
        self.query.selectAll()

    def select_chapter(self, index):
        with QSignalBlocker(self.query):
            self.query.clear()
        self.chapters.setCurrentIndex(index)
        self.page.setDocument(self.documents[index])
        self.page.moveCursor(QTextCursor.Start)
        self.search()

    def search(self):
        self.delay.stop()
        self.hits.clear()
        self.page.setExtraSelections([])
        value = self.query.text().strip()
        if value:
            for i, doc in enumerate(self.documents):
                cursor = QTextCursor(doc)
                while not (cursor := doc.find(value, cursor)).isNull():
                    self.hits.append((i, cursor))
        self.index = 0
        self.before.setEnabled(len(self.hits) > 1)
        self.after.setEnabled(len(self.hits) > 1)
        if self.hits:
            self.step(0)
        else:
            self.counter.setText("未找到" if value else "")
            cursor = self.page.textCursor()
            cursor.clearSelection()
            self.page.setTextCursor(cursor)

    def step(self, delta):
        if self.delay.isActive():
            self.search()
        elif self.hits:
            self.index = (self.index + delta) % len(self.hits)
            index, cursor = self.hits[self.index]
            self.chapters.setCurrentIndex(index)
            if self.page.document() is not self.documents[index]:
                self.page.setDocument(self.documents[index])
            marker = QTextEdit.ExtraSelection()
            marker.cursor = cursor
            marker.format.setBackground(QColor("#FFDB80"))
            marker.format.setForeground(QColor("#423112"))
            self.page.setExtraSelections([marker])
            point = QTextCursor(cursor)
            point.clearSelection()
            self.page.setTextCursor(point)
            self.page.ensureCursorVisible()
            bar = self.page.verticalScrollBar()
            bar.setValue(
                bar.value() + self.page.cursorRect().center().y() - self.page.viewport().height() // 2
            )
            self.counter.setText(f"{self.index + 1} / {len(self.hits)}")
