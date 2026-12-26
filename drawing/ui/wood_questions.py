# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""手动转发缺项或把客户答复带回对话整理。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit, QSplitter, QWidget

from desktop_style import button, label, layout
from drawing.millwork.questions import checklist, questions


class QuestionsDialog(QDialog):
    def __init__(self, parent, brief, data):
        super().__init__(parent)
        self.setWindowTitle("核对需求 · 整理追问")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        screen = self.screen().availableGeometry()
        self.resize(min(920, screen.width() - 45), min(665, screen.height() - 62))
        box = layout(self, vertical=True, margin=16, gap=10)
        rows = questions(brief, data)
        head = layout()
        head.addWidget(label("整理追问", "h2"))
        head.addStretch()
        self.copy_button = button("复制问题", self.copy_questions, "flat")
        head.addWidget(self.copy_button)
        box.addLayout(head)
        box.addWidget(
            label(
                "可先编辑问题再复制。下方可填入答复或直接粘贴聊天记录。软件不会自动发送消息。",
                "detail",
                wrap=True,
            )
        )
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        self.ask = QPlainTextEdit()
        self.ask.setAccessibleName("待确认问题")
        self.ask.setMinimumHeight(86)
        self.ask.setPlainText(checklist(rows))
        self.ask.textChanged.connect(self.changed)
        split.addWidget(self.ask)
        bottom = QWidget()
        pane = layout(bottom, vertical=True, gap=7)
        title = layout()
        title.addWidget(label("收到的答复", "lead"))
        title.addStretch()
        self.form = "\n".join(q.reply for q in rows if q.reply)
        self.format_button = button("填写答复格式", self.use_format, "flat")
        self.format_button.setToolTip("仅在答复为空时填入带编号的缺项，不会提供预设尺寸。")
        title.addWidget(self.format_button)
        pane.addLayout(title)
        self.reply = QPlainTextEdit()
        self.reply.setAccessibleName("补充答复原话")
        self.reply.setPlaceholderText("按构件编号分行。可先点「填写答复格式」，再把待填写替换成收到的数值。")
        self.reply.setMinimumHeight(64)
        self.reply.textChanged.connect(self.changed)
        pane.addWidget(self.reply, 1)
        split.addWidget(bottom)
        split.setSizes([270, 215])
        box.addWidget(split, 1)
        below = layout()
        self.notice = label("", "note", wrap=True)
        below.addWidget(self.notice, 1)
        below.addWidget(button("返回", self.reject, "flat"))
        self.use = button("整理答复", self.accept, "primary", "rename")
        below.addWidget(self.use)
        box.addLayout(below)
        self.changed()

    def changed(self):
        text = self.reply.toPlainText().strip()
        self.use.setEnabled(bool(text) and text != self.form and len(text) <= 12000)
        self.copy_button.setEnabled(bool(self.ask.toPlainText().strip()))
        self.format_button.setEnabled(bool(self.form) and not text)
        self.notice.setText(
            "请按房间分批，每次不超过 12000 字。"
            if len(text) > 12000
            else "下一步先核对提取结果，再选取要补入的字段。"
        )

    def use_format(self):
        if not self.reply.toPlainText().strip():
            self.reply.setPlainText(self.form)
            self.reply.setFocus()
            self.reply.find("待填写")

    def copy_questions(self):
        QApplication.clipboard().setText(self.ask.toPlainText())
        self.notice.setText("已复制上方问题。客户的回复可粘贴到下方。")
