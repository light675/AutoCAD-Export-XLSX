# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""项目知识库。导入只形成提议，采用、修改与撤回均需要本机人工操作。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHeaderView,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
)

from desktop_style import Choice, button, field, label, labeled, layout
from drawing.mcp.workspace import FOLDER, Workspace, _ordinary
from drawing.millwork.fields import INDEX
from drawing.millwork.form import load_form
from drawing.millwork.knowledge import (
    COLORS,
    FIELDS,
    KINDS,
    OPTIONAL,
    Rule,
    learn_brief,
    learn_layers,
    load_knowledge,
    save_knowledge,
)

from .studio_dialogs import end_row
from .studio_result import feature

TYPES = {key: INDEX[key].title for key in OPTIONAL} | {"layers": "图层颜色"}


def scope(rule):
    return " · ".join(item for item in (rule.room, rule.material) if item) or "整个项目"


def describe(rule):
    what = f"{TYPES[rule.section]} · {feature(rule.section, rule.field)}"
    before = f"{rule.before} → " if rule.before is not None else ""
    return f"{what}    {before}{rule.value}    ·    {scope(rule)}"


def number_color(value):
    if not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= 255:
        raise ValueError("图层颜色请填写 1 至 255 的索引色号。")
    return int(value)


class RuleEditor(QDialog):
    def __init__(self, owner, old=None):
        super().__init__(owner)
        self.setWindowTitle("修订做法" if old else "新增做法")
        self.setObjectName("studioDialog")
        self.setMinimumWidth(510)
        panel = layout(self, vertical=True, margin=22, gap=11)
        self.kind, self.section, self.key = Choice(), Choice(), Choice()
        self.kind.addItems(["偏好", "规范", "案例", "修正"])
        for k, title in TYPES.items():
            self.section.addItem(title, k)
        self.value = field("采用的值", 80)
        self.before = field("原值", 80)
        self.source = field("例如  展厅柜样板", 160)
        self.reason = field("为什么希望保留这一做法？", 160)
        self.room, self.material = field("不限房间", 160), field("不限材质", 160)
        for group in (
            (("分类", self.kind), ("适用对象", self.section)),
            (("项目", self.key), ("采用值", self.value), ("原值", self.before)),
            (("房间（可选）", self.room), ("材质（可选）", self.material)),
            (("来源", self.source),),
            (("原因", self.reason),),
        ):
            row = layout()
            for title, control in group:
                row.addLayout(labeled(title, control), 1)
            panel.addLayout(row)
        self.hint = label("", "note", wrap=True)
        panel.addWidget(self.hint)
        self.error = label("", "warning", wrap=True)
        self.error.hide()
        panel.addWidget(self.error)
        self.submit = end_row(self, panel, "提交审核", self.propose)
        self.old = old
        self.owner = owner
        self.key.currentIndexChanged.connect(self.guide)
        self.kind.currentTextChanged.connect(self.refresh)
        self.section.currentIndexChanged.connect(self.refresh)
        self.refresh()
        if old:
            self.kind.setCurrentText(old.kind)
            self.section.setCurrentIndex(self.section.findData(old.section))
            self.key.setCurrentIndex(self.key.findData(old.field))
            self.value.setText(str(old.value))
            self.before.setText(str(old.value) if old.kind == "修正" else "")
            self.room.setText(old.room)
            self.material.setText(old.material)
            self.source.setText(old.source)
            for control in (self.kind, self.section, self.key):
                control.setEnabled(False)

    def refresh(self):
        section, kind = self.section.currentData(), self.kind.currentText()
        self.key.clear()
        if section == "layers":
            for name in sorted(COLORS):
                self.key.addItem(name, name)
        else:
            for key, item in FIELDS[section].items():
                if key in OPTIONAL[section] or (
                    kind == "规范" and item.kind in {"choice", "mm", "count"} and key not in {"x", "z"}
                ):
                    self.key.addItem(item.title, key)
        for control in (self.room, self.material):
            control.setEnabled(section != "layers")
        self.before.setEnabled(kind == "修正")
        self.guide()

    def guide(self):
        section, key = self.section.currentData(), self.key.currentData()
        if not key:
            return
        if section == "layers":
            hint = "请填写 1 至 255 的索引色号。颜色用于整张图。"
        else:
            item = FIELDS[section][key]
            hint = (
                "、".join(item.choices)
                if item.choices
                else ("整数" if item.kind == "count" else "单位为毫米")
            )
        self.hint.setText(f"{hint}。提交后需要审核，采用前不会影响绘制。".replace("。。", "。"))

    def propose(self):
        section = self.section.currentData()
        try:
            kind = self.kind.currentText()
            value = self.value.text().strip()
            old_value = self.before.text().strip() if kind == "修正" else None
            if section == "layers":
                value = number_color(value)
                if old_value is not None:
                    old_value = number_color(old_value)
            rule = Rule(
                kind,
                section,
                self.key.currentData(),
                value,
                self.source.text(),
                self.reason.text(),
                self.room.text() if section != "layers" else "",
                self.material.text() if section != "layers" else "",
                old_value,
            )
            book = self.owner.book.propose(rule, replacing=self.old.key if self.old else "")
            if self.owner.commit(book):
                self.accept()
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()


class Suggestions(QDialog):
    def __init__(self, parent, rules):
        super().__init__(parent)
        self.setWindowTitle("从历史设计提取做法")
        self.setObjectName("studioDialog")
        self.resize(620, 455)
        self.rules = rules
        content = layout(self, vertical=True, margin=18)
        content.addWidget(label("选择要保留的做法", "h2"))
        content.addWidget(
            label("这里只列出可复用的做法。不会导入项目名称、客户、现场位置和外廓尺寸。", "detail", wrap=True)
        )
        self.items = QListWidget()
        for rule in rules:
            item = QListWidgetItem(describe(rule))
            item.setCheckState(Qt.Checked)
            item.setToolTip(f"{rule.source}   ·   {rule.reason}")
            self.items.addItem(item)
        content.addWidget(self.items, 1)
        self.submit = end_row(self, content, "加入待审核")
        self.items.itemChanged.connect(lambda: self.submit.setEnabled(bool(self.chosen())))

    def chosen(self):
        return [r for i, r in enumerate(self.rules) if self.items.item(i).checkState() == Qt.Checked]


class Library(QDialog):
    def __init__(self, owner, root):
        super().__init__(owner)
        self.setObjectName("studioDialog")
        self.setWindowTitle("设计知识库")
        self.work = Workspace(root, allow_output=True)
        self.book = load_knowledge(self.work.root / FOLDER)
        self.changed = False
        screen = self.screen().availableGeometry()
        self.resize(min(890, screen.width() - 60), min(615, screen.height() - 65))
        body = layout(self, vertical=True, margin=20, gap=13)
        head = layout()
        head.addWidget(label("设计知识库", "heading"))
        head.addStretch()
        self.learn = button("从文件提取", style="compactAction", glyph="file")
        menu = QMenu(self.learn)
        for text, kind in (
            ("已核对的需求书", "brief"),
            ("比较两版需求书", "changes"),
            ("DXF 图层配色", "layers"),
        ):
            menu.addAction(text, lambda checked=False, kind=kind: self.import_rules(kind))
        self.learn.setMenu(menu)
        head.addWidget(self.learn)
        self.add = button("新增做法", lambda: self.edit(False), "primary", "plus")
        head.addWidget(self.add)
        body.addLayout(head)
        sub = label(
            f"项目  {self.work.root.name}    ·    只使用已采用的做法。关闭偏好后，项目规范仍会核对。",
            "detail",
            wrap=True,
        )
        sub.setToolTip(str(self.work.root))
        body.addWidget(sub)
        filters = layout()
        self.search = field("搜索做法、用料、来源或房间")
        self.status = Choice()
        self.status.addItems(["全部状态", "待审核", "已采用", "已撤回", "已替换"])
        self.kind = Choice()
        self.kind.addItems(["全部分类", *KINDS])
        filters.addWidget(self.search, 1)
        filters.addWidget(self.status)
        filters.addWidget(self.kind)
        filters.addWidget(button("刷新", self.reload, "flat"))
        body.addLayout(filters)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["状态", "分类", "对象与做法", "采用值", "适用范围", "版本"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for i, width in ((0, 87), (1, 74), (3, 90), (5, 74)):
            self.table.setColumnWidth(i, width)
        for i in (2, 4):
            header.setSectionResizeMode(i, QHeaderView.Stretch)
        body.addWidget(self.table, 1)
        self.note = label("", "detail", wrap=True)
        self.note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.note)
        footer = layout()
        self.count = label("", "note")
        footer.addWidget(self.count)
        footer.addStretch()
        self.modify = button("修订", lambda: self.edit(True))
        self.revoke = button("撤回", lambda: self.decide(False), "danger")
        self.adopt = button("采用", lambda: self.decide(True), "primary")
        for item in (self.modify, self.revoke, self.adopt, button("关闭", self.accept)):
            item.setAutoDefault(False)
            footer.addWidget(item)
        body.addLayout(footer)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.status.currentIndexChanged.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self.select)
        self.refresh()

    def reload(self):
        try:
            self.work.check()
            self.book = load_knowledge(self.work.root / FOLDER)
            self.refresh()
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法刷新", str(exc))

    def commit(self, book):
        try:
            save_knowledge(self.work.outputs(create=True), book, self.book.revision)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "此次没有保存", str(exc))
            return False
        self.changed = True
        self.book = book
        self.search.clear()
        self.status.setCurrentIndex(0)
        self.kind.setCurrentIndex(0)
        self.refresh()
        return True

    def refresh(self):
        query = self.search.text().strip().casefold()
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.rows = []
        for r in reversed(self.book.history):
            if self.status.currentIndex() and self.status.currentText() != r.status:
                continue
            if self.kind.currentIndex() and self.kind.currentText() != r.kind:
                continue
            if query not in " ".join((describe(r), r.source, r.reason, r.reviewer)).casefold():
                continue
            i = len(self.rows)
            self.rows.append(r)
            self.table.insertRow(i)
            values = [
                r.status,
                r.kind,
                f"{TYPES[r.section]} · {feature(r.section, r.field)}",
                str(r.value),
                scope(r),
                f"v{r.version}",
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(describe(r))
                self.table.setItem(i, col, item)
        self.table.blockSignals(False)
        self.count.setText(f"已采用 {len(self.book.active)} 项    ·    当前显示 {len(self.rows)} 项")
        if self.rows:
            self.table.selectRow(0)
        self.select()

    def selected(self):
        i = self.table.currentRow()
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def select(self):
        r = self.selected()
        self.adopt.setEnabled(bool(r and r.status == "待审核"))
        self.modify.setEnabled(bool(r and r.status == "已采用"))
        self.revoke.setEnabled(bool(r and r.status in {"已采用", "待审核"}))
        if r:
            text = f"{describe(r)}\n来源    {r.source}    ·    {r.reason}    ·    审核人    {r.reviewer or '尚未审核'}"
        else:
            text = (
                "没有匹配的做法。"
                if self.book.history
                else "可以先新增一项常用做法，或从已完成的项目中提取。"
            )
        self.note.setText(text)

    def edit(self, modify):
        old = self.selected() if modify else None
        if modify and (not old or old.status != "已采用"):
            return
        editor = RuleEditor(self, old)
        editor.exec()
        editor.deleteLater()

    def decide(self, accept):
        row = self.selected()
        if not row:
            return
        action = "采用" if accept else "撤回"
        reviewer, ok = QInputDialog.getText(
            self, f"{action}这项做法", f"{describe(row)}\n请填写审核人姓名，确认{action}。"
        )
        if ok:
            try:
                self.commit(self.book.decide(row.key, row.version, reviewer, accept=accept))
            except ValueError as exc:
                QMessageBox.warning(self, "请核对", str(exc))

    def import_rules(self, kind):
        def choose(title, layer=False):
            selection = QFileDialog.getOpenFileName(
                self, title, str(self.work.root), "DXF 图纸 (*.dxf)" if layer else "需求书 (*.docx *.json)"
            )[0]
            if not selection:
                return None
            path = Path(selection)
            Workspace(path.parent).check()
            return _ordinary(path)

        try:
            before = None
            if kind == "changes":
                first = choose("选择修改前的需求书")
                if not first:
                    return
                before = load_form(first)
            path = choose("选择历史 DXF" if kind == "layers" else "选择确认后的需求书", kind == "layers")
            if not path:
                return
            name, ok = QInputDialog.getText(self, "记录来源", "为这次导入取一个不含客户信息的名称")
            if not ok or not name.strip():
                return
            if kind == "layers":
                rules = list(learn_layers(path, name, "从 DXF 提取图层索引色"))
            else:
                why = "两版需求书的差异" if before else "历史需求书中的做法"
                rules = list(learn_brief(load_form(path), name, why, before=before))

            def identity(r):
                return r.section, r.field, r.room, r.material, r.value

            existing = {identity(r) for r in self.book.history if r.status in {"待审核", "已采用"}}
            rules = list({identity(r): r for r in rules if identity(r) not in existing}.values())
            if not rules:
                QMessageBox.information(
                    self, "提取完成", "没有发现新的可复用做法。请检查字段、图层或两版的区别。"
                )
                return
            dialog = Suggestions(self, rules)
            if dialog.exec() == QDialog.Accepted:
                book = self.book
                for rule in dialog.chosen():
                    book = book.propose(rule)
                self.commit(book)
            dialog.deleteLater()
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            QMessageBox.warning(self, "无法提取", str(exc)[:300])
