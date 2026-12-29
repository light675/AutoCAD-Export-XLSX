# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对话首页、三种模式与输入框。"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QTextOption
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QPlainTextEdit,
    QSizePolicy,
    QWidget,
)

from desktop_style import Choice, button, frame, label, layout
from desktop_visuals import GREEN, MUTED, icon
from drawing.assistant.session import MODES

from .studio_style import CabinetFigure

ORDER = ("draw", "review", "complete")
DESCRIPTIONS = {
    "draw": (
        "今天想画点什么？",
        "把参考图和用料表拖进来，说说你想要的效果。",
        "例如，按图做四扇门，每格三层板，首扇铰链在左侧。",
    ),
    "review": (
        "这张图有哪些地方要核对？",
        "选一张图，检查尺寸、重复线和遗漏的标注。原图保持不变。",
        "有特别想检查的地方吗？也可以直接发送图纸。",
    ),
    "complete": (
        "把缺少的尺寸补上",
        "添加毫米制 DXF，按矩形轮廓补齐宽高标注，另存一份新图。",
        "按实测轮廓补标。无需填写额外要求。",
    ),
}


def centered(widget, width=862):
    row = QWidget()
    bar = layout(row, gap=0)
    bar.addStretch(1)
    widget.setMaximumWidth(width)
    bar.addWidget(widget, 10000)
    bar.addStretch(1)
    return row


class Welcome(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.setObjectName("studio")
        body = layout(self, vertical=True, margin=(8, 5, 8, 8), gap=10)
        body.addStretch(4)
        self.figure = CabinetFigure()
        body.addWidget(self.figure)
        self.title = label("", "studioHero", wrap=True)
        self.title.setAlignment(Qt.AlignCenter)
        body.addWidget(self.title)
        self.caption = label("", "introCaption", wrap=True)
        self.caption.setAlignment(Qt.AlignCenter)
        body.addWidget(self.caption)
        self.actions = QWidget()
        row = layout(self.actions, margin=(0, 12, 0, 0), gap=10)
        row.addStretch()
        self.demo = button("试一套玄关柜", studio.demo, "compactAction", "cube")
        self.example = button("画一个矩形", studio.example, "compactAction", "compass")
        self.attach = button("选择图纸", studio.browse, "compactAction", "folder")
        for item in (self.demo, self.example, self.attach):
            row.addWidget(item)
        row.addStretch()
        body.addWidget(self.actions)
        body.addStretch(5)

    def mode(self, name):
        title, caption, _ = DESCRIPTIONS[name]
        self.title.setText(title)
        self.caption.setText(caption)
        self.example.setVisible(name == "draw")
        self.demo.setVisible(name == "draw")

    def compact(self, height):
        self.figure.setVisible(height >= 560)
        self.figure.setFixedHeight(min(182, max(85, height - 495)))
        self.actions.setVisible(height >= 470)
        self.caption.setVisible(height >= 445)


class Prompt(QPlainTextEdit):
    submit = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("prompt")
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setAccessibleName("输入需要绘制或检查的内容")
        self.setAcceptDrops(False)
        self.setTabChangesFocus(True)
        self.setFixedHeight(85)
        self.composing = False

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if (
            event.key() in (Qt.Key_Return, Qt.Key_Enter)
            and not self.composing
            and not event.modifiers() & (Qt.ShiftModifier | Qt.AltModifier)
        ):
            if not event.isAutoRepeat():
                self.submit.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class Composer(QFrame):
    def __init__(self, studio):
        super().__init__()
        self.setObjectName("draftBox")
        self.studio = studio
        self.body = layout(self, vertical=True, margin=(14, 13, 14, 11), gap=8)
        top = layout(gap=5)
        self.options = options = frame("controls")
        options.setMinimumHeight(40)
        modes = layout(options, margin=3, gap=1)
        self.group = QButtonGroup(self)
        self.modes = {}
        for mode, glyph in zip(ORDER, ("compass", "search", "rename"), strict=True):
            choice = button(MODES[mode], lambda _=False, m=mode: studio.set_mode(m), "mode", glyph)
            choice.setToolTip(DESCRIPTIONS[mode][1])
            choice.setCheckable(True)
            self.group.addButton(choice)
            modes.addWidget(choice)
            self.modes[mode] = choice
        self.modes["draw"].setChecked(True)
        top.addWidget(options)
        top.addStretch()
        self.owner = Choice()
        self.owner.setAccessibleName("要试画的构件编号")
        self.owner.setMaximumWidth(163)
        self.owner.currentIndexChanged.connect(studio.change_owner)
        self.owner.hide()
        top.addWidget(self.owner)
        self.body.addLayout(top)
        self.attached = QWidget()
        attachments = layout(self.attached, gap=6)
        self.chips = {}
        for name in ("source", "materials"):
            chip = button("", lambda _=False, key=name: studio.remove(key), "attachment", "x")
            chip.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            attachments.addWidget(chip)
            self.chips[name] = chip
        attachments.addStretch()
        self.body.addWidget(self.attached)
        self.attached.hide()
        self.carry = QWidget()
        carry = layout(self.carry, gap=2)
        self.previous = button("补充上一条要求", studio.restore_context, "flat", "history")
        self.previous.setStyleSheet("text-align:left")
        self.previous.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        carry.addWidget(self.previous, 1)
        carry.addWidget(button("单独提问", studio.drop_context, "bare"))
        self.body.addWidget(self.carry)
        self.carry.hide()
        self.prompt = Prompt()
        self.prompt.installEventFilter(self)
        self.prompt.submit.connect(studio.submit)
        self.prompt.textChanged.connect(studio.changed)
        self.body.addWidget(self.prompt)
        footer = layout(gap=11)
        self.pick = button("添加附件", studio.browse, "studioAction", "clip")
        self.pick.setToolTip("选择图纸或材料清单，也可以从文件夹直接拖入")
        footer.addWidget(self.pick)
        self.preferences = QCheckBox("使用设计偏好")
        self.preferences.setToolTip("复用当前项目已审核的案例与偏好。项目规范始终核对。")
        self.preferences.setChecked(True)
        self.preferences.toggled.connect(studio.preferences_changed)
        footer.addWidget(self.preferences)
        footer.addStretch()
        self.hint = label("Shift + Enter 换行", "small")
        footer.addWidget(self.hint)
        self.send = button("", studio.submit, "send", "send", color="#FFFFFF")
        self.send.setIconSize(QSize(22, 22))
        self.send.setAccessibleName("发送要求")
        self.send.setToolTip("发送  Enter")
        footer.addWidget(self.send)
        self.body.addLayout(footer)
        self.send.setEnabled(False)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.setProperty("focus", event.type() == QEvent.FocusIn)
            self.style().unpolish(self)
            self.style().polish(self)
        return super().eventFilter(watched, event)

    def fill(self, chat):
        self.modes[chat.mode].setChecked(True)
        for name, choice in self.modes.items():
            choice.setIcon(
                icon(
                    {"draw": "compass", "complete": "rename", "review": "search"}[name],
                    GREEN if name == chat.mode else MUTED,
                )
            )
        self.preferences.setVisible(chat.mode != "complete")
        self.preferences.setChecked(chat.preferences)
        self.owner.blockSignals(True)
        self.owner.clear()
        self.owner.addItem("选择试画编号", "")
        for name in chat.owners:
            self.owner.addItem(name, name)
        self.owner.setCurrentIndex(max(0, self.owner.findData(chat.owner)))
        self.owner.setVisible(bool(chat.owners))
        self.owner.blockSignals(False)
        self.carry.setVisible(bool(chat.context))
        self.prompt.setPlaceholderText(
            "在这里补充，或点击上方原话直接修改。" if chat.context else DESCRIPTIONS[chat.mode][2]
        )
        if self.prompt.toPlainText() != chat.draft:
            self.prompt.setPlainText(chat.draft)
        self.attached.setVisible(bool(chat.files.source or chat.files.materials))
        self.elide(chat)

    def elide(self, chat):
        width = max(130, (self.width() - 58) // (2 if chat.files.source and chat.files.materials else 1))
        metrics = QFontMetrics(self.pick.font())
        for name, text in (("source", chat.files.title()), ("materials", chat.files.materials)):
            chip = self.chips[name]
            chip.setVisible(bool(text))
            if text:
                chip.setText(metrics.elidedText(text, Qt.ElideMiddle, width - 56).replace("&", "&&"))
                chip.setToolTip(f"{text}\n点击移除")
                chip.setAccessibleName("移除附件 " + text)
        if chat.context:
            words = " ".join(chat.context.split())
            self.previous.setText(
                "接着补充    "
                + metrics.elidedText(words, Qt.ElideRight, max(80, self.width() - 265)).replace("&", "&&")
            )
            self.previous.setToolTip("点击编辑完整要求")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "prompt"):
            self.elide(self.studio.chat)
            self.hint.setVisible(self.studio.busy or self.width() >= 565)
            for choice in self.modes.values():
                choice.setIconSize(QSize(16, 16) if self.width() >= 540 else QSize(0, 0))

    def lock(self, busy):
        for control in (
            *self.modes.values(),
            self.attached,
            self.carry,
            self.prompt,
            self.pick,
            self.preferences,
            self.owner,
        ):
            control.setEnabled(not busy)
        for control in (
            self.attached,
            self.carry,
            self.prompt,
            self.pick,
            self.preferences,
            self.owner,
            self.options,
        ):
            if busy:
                control.hide()
            elif control in (self.prompt, self.pick, self.options):
                control.show()
        if not busy:
            self.fill(self.studio.chat)
        self.hint.setVisible(busy or self.width() >= 565)
        self.hint.setText(
            "正在复测，请稍候"
            if self.studio.approving
            else "点击右侧方块停止本轮"
            if busy
            else "Shift + Enter 换行"
        )
        self.send.setIcon(icon("stop" if busy else "send", "#FFFFFF"))
        self.send.setToolTip("停止本轮" if busy else "发送  Enter")
        self.send.setAccessibleName("停止本轮" if busy else "发送要求")
