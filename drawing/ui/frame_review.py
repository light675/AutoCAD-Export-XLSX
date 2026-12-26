# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""核价时并排检查同号图框。只返回跳转目标，不写入报价或决定是否计入。"""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHeaderView,
    QPlainTextEdit,
    QTableView,
)

from desktop_style import Choice, button, frame, label, layout
from drawing.revisions.frames import FramePair


def _spec(part):
    if part is None:
        return "—"
    return f"第 {part.quote} 行    {part.name or '缺名称'}\n{part.measurement}"


class _Rows(QAbstractTableModel):
    headers = ("对照结果", "左框明细  /  mm", "右框明细  /  mm", "变化  ·  右减左")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def replace(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=None):
        return len(self.rows) if not parent or not parent.isValid() else 0

    def columnCount(self, parent=None):
        return len(self.headers)

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]
        return None

    def data(self, index, role):
        if not index.isValid():
            return None
        d = self.rows[index.row()]
        c = index.column()
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            if c == 0:
                return d.label
            if c == 1:
                return _spec(d.left)
            if c == 2:
                return _spec(d.right)
            return d.detail or "明细相同，请核位置"
        if role == Qt.BackgroundRole and not c:
            return QColor("#FFF0D7" if d.fields else "#E4F4EE")
        if role == Qt.ForegroundRole and not c:
            return QColor("#955400" if d.fields else "#166355")
        if role == Qt.TextAlignmentRole and not c:
            return Qt.AlignCenter
        return None


class FrameDialog(QDialog):
    def __init__(self, parent, pairs: list[FramePair], selected=None):
        super().__init__(parent)
        self.pairs = pairs
        self.editor = parent.editor
        self.target = None
        self.setWindowTitle("图框对照  ·  图纸出表")
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint)
        self.resize(
            min(1060, self.screen().availableGeometry().width() - 60),
            min(670, self.screen().availableGeometry().height() - 90),
        )
        self.setStyleSheet(
            "QDialog{background:#F1F5F4} QPlainTextEdit{background:#F6FAF9;color:#284D47;border:0;padding:6px}"
        )
        outer = layout(self, vertical=True, margin=16, gap=10)
        head = layout(gap=10)
        head.addWidget(label("图框对照", "heading"))
        self.choice = Choice()
        self.choice.setAccessibleName("选择一组图框")
        self.choice.setMinimumContentsLength(12)
        self.choice.setSizeAdjustPolicy(Choice.AdjustToMinimumContentsLengthWithIcon)
        self.choice.addItems([f"{i} / {len(pairs)}    {pair.title}" for i, pair in enumerate(pairs, 1)])
        self.choice.currentIndexChanged.connect(self.select_pair)
        head.addWidget(self.choice, 1)
        self.previous = button("上一组", lambda: self.step(-1), "flat")
        self.following = button("下一组", lambda: self.step(1), "flat")
        head.addWidget(self.previous)
        head.addWidget(self.following)
        outer.addLayout(head)
        panel = frame()
        body = layout(panel, vertical=True, margin=12, gap=8)
        bar = layout(gap=6)
        self.stats = label("", "field", wrap=True)
        bar.addWidget(self.stats, 1)
        self.only = QCheckBox("只看差异")
        self.only.toggled.connect(self.redraw)
        bar.addWidget(self.only)
        body.addLayout(bar)
        self.model = _Rows(self)
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(63)
        self.view.setColumnWidth(0, 110)
        header = self.view.horizontalHeader()
        header.setMinimumSectionSize(108)
        header.setSectionResizeMode(0, QHeaderView.Interactive)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.Stretch)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setAlternatingRowColors(True)
        self.view.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.view.selectionModel().currentChanged.connect(self.explain)
        body.addWidget(self.view, 1)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        self.info.setFixedHeight(98)
        body.addWidget(self.info)
        body.addWidget(
            label(
                "左框仅作对照。只在一边出现可能是重名或缺件，明细相同也可能安装在不同位置。请查原图再取舍。",
                "small",
                wrap=True,
            )
        )
        outer.addWidget(panel, 1)
        actions = layout(gap=7)
        actions.addWidget(button("关闭", self.reject, "flat"))
        actions.addStretch()
        self.buttons = {}
        for side in ("left", "right"):
            btn = button("", lambda checked=False, s=side: self.jump(s))
            actions.addWidget(btn)
            self.buttons[side] = btn
        outer.addLayout(actions)
        pick = next((i for i, p in enumerate(pairs) if any(x.quote - 1 == selected for x in p.a + p.b)), 0)
        self.choice.setCurrentIndex(pick)
        if not pick:
            self.select_pair()
        if selected is not None:
            for pos, d in enumerate(self.model.rows):
                if any(x and x.quote - 1 == selected for x in (d.left, d.right)):
                    self.view.setCurrentIndex(self.model.index(pos, 0))
                    break

    def step(self, delta):
        self.choice.setCurrentIndex(self.choice.currentIndex() + delta)

    def select_pair(self, *_):
        idx = self.choice.currentIndex()
        self.previous.setEnabled(idx > 0)
        self.following.setEnabled(idx < len(self.pairs) - 1)
        pair = self.pairs[idx]
        self.all_rows = pair.compare()
        count = sum(bool(d.fields) for d in self.all_rows)
        self.stats.setText(
            f"左框 {pair.a[0].frame}   {len(pair.a)} 行     /     右框 {pair.b[0].frame}   {len(pair.b)} 行     ·     差异 {count} 项    相同 {len(self.all_rows) - count} 项"
        )
        self.only.setEnabled(0 < count < len(self.all_rows))
        if not self.only.isEnabled():
            self.only.setChecked(False)
        self.redraw()

    def redraw(self, *_):
        self.model.replace([x for x in self.all_rows if x.fields or not self.only.isChecked()])
        self.view.setCurrentIndex(self.model.index(0, 0))
        self.explain()

    def explain(self, *_):
        current = self.view.currentIndex()
        if not current.isValid():
            return
        delta = self.model.rows[current.row()]
        text = []
        for side, title in (("left", "左"), ("right", "右")):
            item = getattr(delta, side)
            btn = self.buttons[side]
            btn.setEnabled(bool(item))
            if item is None:
                btn.setText(f"{title}侧未配对")
                continue
            row = item.quote - 1
            dest = "分组取舍" if row in self.editor.groups else "明细复核"
            btn.setText(f"{title}框  ·  转到{dest}")
            state = self.editor.calc.states.get(row, "")
            text.append(f"{title}    {item.frame}    {state}    {item.spec}    {item.metadata}")
        if delta.left and delta.right:
            text.append(f"配对依据    {delta.evidence}    {delta.detail.replace(chr(10), '    ')}")
        else:
            text.append(delta.evidence)
        self.info.setPlainText("\n".join(text))

    def jump(self, side):
        delta = self.model.rows[self.view.currentIndex().row()]
        item = getattr(delta, side)
        if item:
            self.target = item.quote - 1
            self.accept()
