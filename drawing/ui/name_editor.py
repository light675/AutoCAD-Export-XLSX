# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""候选名称可直接选择或输入。只打开与关闭单元格不会自动采纳。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QLineEdit, QStyledItemDelegate

from desktop_style import Choice


class NameEditor(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        model = index.model()
        review = model.compare(model.visible[index.row()])
        if not review.options or (not review.conflict and review.choice):
            editor = QLineEdit(parent)
            editor.setStyleSheet("QLineEdit {min-height:26px;}")
            editor.setMaxLength(80)
            return editor
        editor = Choice(parent)
        editor.setStyleSheet(
            "QComboBox {min-height:26px;padding-left:4px;} QLineEdit {min-height:24px;padding:0px;border:0px;}"
        )
        editor.setEditable(True)
        editor.setInsertPolicy(QComboBox.NoInsert)
        editor.setCompleter(None)
        editor.lineEdit().setMaxLength(80)
        editor.lineEdit().setPlaceholderText("选择或自行填写")
        editor.addItems(review.options)
        editor.setCurrentIndex(-1)
        editor.activated.connect(lambda _: self.finish(editor))
        return editor

    def finish(self, editor):
        self.commitData.emit(editor)
        self.closeEditor.emit(editor)

    def setEditorData(self, editor, index):
        value = index.data(Qt.EditRole) or ""
        if isinstance(editor, QComboBox):
            editor.setCurrentIndex(editor.findText(value))
            editor.setEditText(value)
        else:
            editor.setText(value)
            editor.selectAll()

    def setModelData(self, editor, model, index):
        value = editor.currentText() if isinstance(editor, QComboBox) else editor.text()
        if value.strip() and value.strip() != index.data(Qt.EditRole):
            model.setData(index, value, Qt.EditRole)
