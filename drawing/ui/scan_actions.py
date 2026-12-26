# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""框选结果与恢复入口。展示建议，不自动替换或计价。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QPlainTextEdit

from desktop_style import button, frame, label, layout
from drawing.columns import DIMS
from drawing.scans.regions import Selection


def line_summary(row):
    code = row.get("部件编号") or "无编号"
    name = row.get("部件名称") or "缺名称"
    size = " × ".join(str(row.get(k) or "—") for k in DIMS)
    return f"{code}   {name}    {size} mm    数量 {row.get('数量') or '—'}"


class SelectionDialog(QDialog):
    def __init__(self, owner, selection: Selection, previous=None, duplicate=False):
        super().__init__(owner)
        self.setWindowTitle("确认框选结果")
        self.choice = ""
        self.resize(620, 410)
        body = layout(self, vertical=True, margin=21, gap=11)
        body.addWidget(label("核对框选内容", "heading"))
        meta = f"第 {selection.page} 页  ·  {len(selection.records)} 行候选"
        if selection.score is not None:
            meta += f"  ·  最低分 {selection.score:.1%}"
        if selection.header:
            meta += "  ·  表头 " + selection.header
        body.addWidget(label(meta, "note", wrap=True))
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setAcceptDrops(False)
        text.setMinimumHeight(68)
        text.setStyleSheet(
            "QPlainTextEdit{background:#FFFFFF;color:#234740;padding:9px;border:1px solid #DCE7E5;border-radius:7px;}"
        )
        text.setPlainText(selection.text or "未识别到文字")
        body.addWidget(text, 1)
        if selection.records:
            area = frame()
            card = layout(area, vertical=True, margin=12, gap=5)
            if previous:
                card.addWidget(label("当前    " + line_summary(previous), "note", wrap=True))
            for row in selection.records[:3]:
                card.addWidget(label("重读    " + line_summary(row), "detail", wrap=True))
            if len(selection.records) > 3:
                card.addWidget(label(f"另有 {len(selection.records) - 3} 条，添加后需逐条核对。", "note"))
            body.addWidget(area)
        note = selection.note or "只有点击确认才会写入复核列表。所有新增或替换的明细都需重新确认。"
        if duplicate:
            note = "当前选区已有明细，添加前请确认没有重复。" + note
        body.addWidget(label(note, "warning" if duplicate or selection.note else "note", wrap=True))
        actions = layout(gap=8)
        actions.addWidget(button("取消", self.reject))
        actions.addStretch()
        actions.addWidget(button("手动补录", lambda: self.pick("manual"), "flat"))
        if selection.records:
            actions.addWidget(
                button("添加候选", lambda: self.pick("add"), "" if previous or duplicate else "primary")
            )
        if previous:
            actions.addWidget(button("替换当前行", lambda: self.pick("replace"), "primary"))
        body.addLayout(actions)
        for i in range(actions.count()):
            item = actions.itemAt(i).widget()
            if item:
                item.setAutoDefault(False)
        text.setFocus(Qt.OtherFocusReason)

    def pick(self, choice):
        self.choice = choice
        self.accept()
