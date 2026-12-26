# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""全屋木作表单。所有页面保留原始输入，只有出图时才把尺寸统一为毫米。"""

from __future__ import annotations

import re
from copy import deepcopy

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QMessageBox, QScrollArea, QSizePolicy, QWidget

from desktop_style import Choice, button, field, frame, label, layout
from drawing.millwork.fields import INDEX, MAX_ROWS, PROJECT, SECTIONS, template


class BriefEditor(QWidget):
    changed = Signal()

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.active = PROJECT
        self.loading = False
        self.data = template()
        self.widgets = {}
        self.row = 0
        self.last = {}
        outer = layout(self, vertical=True, gap=10)
        menu = layout(gap=4)
        self.tabs = {}
        for section in SECTIONS:
            b = button(section.title, lambda _=False, s=section: self.section(s), "tab")
            b.setStyleSheet("padding:0px 6px")
            b.setCheckable(True)
            self.tabs[section.key] = b
            menu.addWidget(b, 1)
        outer.addLayout(menu)
        body = frame()
        outer.addWidget(body, 1)
        box = layout(body, vertical=True, margin=(16, 14, 16, 12), gap=10)
        bar = layout(gap=8)
        self.title = label("", "h2")
        bar.addWidget(self.title)
        self.records = Choice()
        self.records.setMinimumWidth(110)
        self.records.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.records.setAccessibleName("当前记录")
        self.records.currentIndexChanged.connect(self.pick)
        bar.addWidget(self.records, 1)
        self.add = button("新增", self.new_row, "flat", "plus")
        self.copy = button("复制", lambda: self.new_row(True), "flat", "copy")
        self.remove = button("移除", self.delete_row, "bare", "x")
        for b in (self.add, self.copy, self.remove):
            bar.addWidget(b)
        bar.addStretch(1)
        self.from_work = button("带入工作台资料", self.workbench, "flat", "company")
        bar.addWidget(self.from_work)
        self.unit = label("毫米   * 必填", "small")
        bar.addWidget(self.unit)
        box.addLayout(bar)
        self.hint = label("", "note", wrap=True)
        self.hint.setMinimumWidth(100)
        box.addWidget(self.hint)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(90)
        box.addWidget(self.scroll, 1)
        self.load(template())

    def load(self, data):
        self.data = deepcopy(data)
        # 这些只是尚未填写的界面占位行，不计入需求书。
        self.last = {}
        for s in SECTIONS[1:]:
            if not self.data[s.key]:
                self.data[s.key] = [{}]
        self.section(PROJECT, 0)

    def payload(self):
        data = deepcopy(self.data)
        for s in SECTIONS[1:]:
            data[s.key] = [
                r for r in data[s.key] if any(v is not None and str(v).strip() for v in r.values())
            ]
        return data

    def record(self):
        rows = self.data[self.active.key]
        return rows if self.active is PROJECT else rows[self.row]

    def caption(self, row, i):
        detail = "   ".join(str(row[k]) for k in ("id", "room", "face", "wall", "name") if row.get(k))
        return f"{i + 1:02d}   " + (detail or "待填写")

    def section(self, section, index=None):
        self.loading = True
        self.last[self.active.key] = self.row
        self.active = section
        rows = self.data[section.key]
        self.row = self.last.get(section.key, 0) if index is None else index
        self.row = 0 if section is PROJECT else min(self.row, len(rows) - 1)
        for key, b in self.tabs.items():
            b.setChecked(key == section.key)
            n = sum(bool(r) for r in self.data[key]) if key != "project" else 0
            b.setToolTip(INDEX[key].hint + (f"   已录入 {n} 条" if n else ""))
        self.title.setText(section.title)
        self.hint.setText(section.hint)
        self.from_work.setVisible(section is PROJECT)
        for b in (self.add, self.remove, self.copy, self.records):
            b.setVisible(section is not PROJECT)
        self.records.clear()
        if section is not PROJECT:
            self.records.addItems([self.caption(r, i) for i, r in enumerate(rows)])
            self.records.setCurrentIndex(self.row)
        self._rebuild()
        self.loading = False

    def _rebuild(self):
        self.widgets = {}
        form = QWidget()
        grid = QGridLayout(form)
        grid.setContentsMargins(0, 3, 9, 4)
        grid.setHorizontalSpacing(13)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(4, 1)
        grid.setColumnMinimumWidth(2, 10)
        grid.setAlignment(Qt.AlignTop)
        row = self.record()
        for i, f in enumerate(self.active.fields):
            value = row.get(f.key)
            value = "" if value is None else str(value)
            r, c = divmod(i, 2)
            if f.choices:
                w = Choice()
                w.addItem("请选择")
                w.addItems(list(f.choices))
                if value and value not in f.choices:
                    w.addItem(value)
                w.setCurrentIndex(max(0, w.findText(value)))
                w.currentIndexChanged.connect(
                    lambda i, k=f.key, control=w: self.change(k, control.currentText() if i > 0 else "")
                )
            elif f.key == "wall":
                w = Choice()
                w.setEditable(True)
                w.setInsertPolicy(Choice.NoInsert)
                w.addItems([str(item["id"]) for item in self.data["walls"] if item.get("id")])
                w.setCurrentText(value)
                w.editTextChanged.connect(lambda val, k=f.key: self.change(k, val))
            else:
                hint = {"mm": "mm", "id": "字母开头", "count": "整数"}.get(
                    f.kind, "选填" if not f.required else "请输入"
                )
                w = field(hint, max(520, len(value)))
                w.setText(value)
                w.textChanged.connect(lambda val, k=f.key: self.change(k, val))
            w.setAccessibleName(f.title)
            w.setMinimumWidth(80)
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            grid.addWidget(label(f.label, "field"), r, c * 3)
            grid.addWidget(w, r, c * 3 + 1)
            self.widgets[f.key] = w
        self.scroll.setWidget(form)
        self.scroll.verticalScrollBar().setValue(0)

    def pick(self, i):
        if not self.loading and i >= 0:
            self.section(self.active, i)

    def change(self, key, value):
        if self.loading:
            return
        if value.strip():
            self.record()[key] = value
        else:
            self.record().pop(key, None)
        if self.active is not PROJECT:
            self.records.setItemText(self.row, self.caption(self.record(), self.row))
        self.changed.emit()

    def workbench(self):
        for source, target in (("project", "title"), ("company", "company"), ("customer", "customer")):
            value = self.owner.details.edits[source].text().strip()
            if not self.widgets[target].text().strip():
                self.widgets[target].setText(value)

    def new_row(self, duplicate=False):
        rows = self.data[self.active.key]
        if len(rows) >= MAX_ROWS:
            QMessageBox.information(self, "已达上限", f"每类最多 {MAX_ROWS} 条，请分批出图。")
            return
        row = dict(self.record()) if duplicate else {}
        row.pop("id", None)
        rows.append(row)
        self.section(self.active, len(rows) - 1)
        self.widgets["id"].setFocus()
        if row:
            self.changed.emit()

    def delete_row(self):
        rows = self.data[self.active.key]
        if (
            self.record()
            and QMessageBox.question(
                self,
                "移除本条",
                f"移除{self.active.title}第 {self.row + 1} 条记录？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        rows.pop(self.row)
        if not rows:
            rows.append({})
        self.section(self.active, min(self.row, len(rows) - 1))
        self.changed.emit()

    def locate(self, key):
        found = re.fullmatch(r"([a-z]+)(?:\[(\d+)\])?(?:\.(\w+))?", key)
        if found and found[1] in INDEX:
            section = INDEX[found[1]]
            nonempty = (
                [i for i, r in enumerate(self.data[section.key]) if r] if section is not PROJECT else []
            )
            ix = int(found[2]) if found[2] else 0
            self.section(section, nonempty[ix] if ix < len(nonempty) else 0)
            focus = self.widgets.get(found[3])
            if focus is not None:
                focus.setFocus()
                self.scroll.ensureWidgetVisible(focus)
            return
        if key == "components":
            self.section(INDEX["cladding"])
            return
        for s in SECTIONS[1:]:
            for i, row in enumerate(self.data[s.key]):
                if str(row.get("id", "")).upper() == key:
                    self.section(s, i)
                    return
