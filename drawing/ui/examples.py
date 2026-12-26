# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""练习入口。练习数据写入用户选定的输出目录，与用户的资料分开。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from desktop_results import open_local
from desktop_style import button, frame, label, layout, scroll_panel

from .. import examples


class Gallery(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("试用样例")
        self.resize(620, min(483, owner.screen().availableGeometry().height() - 60))
        self.kind = ""
        self.buttons = {}
        body = layout(self, vertical=True, margin=(22, 19, 22, 15), gap=10)
        body.addWidget(label("选择一个练习", "heading"))
        body.addWidget(
            label("数据均为虚构。练习文件保存在当前输出目录下，已有文件会保留。", "note", wrap=True)
        )
        scroll, items = scroll_panel()
        items.setContentsMargins(0, 0, 0, 0)
        items.setSpacing(9)
        body.addWidget(scroll, 1)
        for key, title, desc, glyph in (
            ("dxf", "图纸核查与报价", "添加 DXF，查看同号冲突、漏写数量和复尺提示。", "file"),
            ("wood", "全屋木作出图", "加载两面墙的需求书，核查护墙板、门套、柜体并试画。", "house"),
            ("scan", "扫描图纸识别", "添加一张扫描表，导出后逐行对照原图纠错。", "checks"),
            ("cabinet", "三维柜体检查", "打开 16 块板组成的双列柜，定位故意错位的层板。", "cube"),
            ("trial", "用切料表试拼", "用两组书柜对照接法，找出偏长的顶板。", "cube"),
            ("compare", "核对复尺改动", "比较两版餐边柜，查看层板尺寸、数量和门板工艺的变化。", "compare"),
            ("correction", "校订 DXF 副本", "预览统一乘号、补全名称和标注矩形。另存校订副本。", "rename"),
            ("names", "给已有表格补名", "对照一份参考表，试着补齐 Excel 中缺少的名称。", "rename"),
        ):
            card = frame()
            line = layout(card, margin=(17, 12, 14, 12), gap=8)
            description = layout(vertical=True, gap=5)
            description.addWidget(label(title, "lead"))
            description.addWidget(label(desc, "note", wrap=True))
            line.addLayout(description, 1)
            self.buttons[key] = button("试用", lambda _=False, k=key: self.choose(k), "flat", glyph)
            line.addWidget(self.buttons[key])
            items.addWidget(card)
        items.addStretch()
        actions = layout()
        actions.addWidget(button("打开全部练习文件", lambda: self.choose("all"), "flat", "folder"))
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        body.addLayout(actions)

    def choose(self, key):
        self.kind = key
        self.accept()


def activate(owner, kind: str):
    if kind == "dxf":
        owner.sources.append([None])
        return
    if kind == "cabinet" and owner.cabinet is not None:
        if (
            QMessageBox.question(
                owner,
                "切换柜体模型",
                "打开练习模型会切换当前柜体。可通过「撤销」恢复当前模型，继续吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        root = examples.create_examples(owner.output, kind)
    except Exception as exc:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(owner, "无法生成练习文件", str(exc))
        return
    else:
        QApplication.restoreOverrideCursor()
    if kind == "scan":
        owner.sources.append([root / examples.IMAGE])
        owner.subtitle.setText("点击「检查并导出」，在核查结果中选择「对照原图」。样例共有五行。")
    elif kind == "wood":
        owner.show_page(7)
        owner.wood.drop_files([root / examples.WOOD])
    elif kind == "correction":
        owner.show_page(8)
        page = owner.correction
        if page.assign(root / examples.CORRECTION) and page.assign("", True):
            page.analyze()
    elif kind == "trial":
        owner.sources.append([root / examples.TRIAL])
        owner.subtitle.setText("点击「检查并导出」，在结果中选择「三维核查」，比较 A、B 两组顶板。")
    elif kind in ("compare", "catalog"):
        owner.show_page(6)
        page = owner.comparison
        page.catalog.setChecked(kind == "catalog")
        names = (
            (examples.CATALOG_OLD, examples.CATALOG_NEW)
            if kind == "catalog"
            else (examples.OLD, examples.NEW)
        )
        page.drop_files([root / name for name in names])
        page.analyze()
    elif kind == "names":
        owner.show_page(4)
        page = owner.naming
        if page.assign(root / examples.TARGET) and page.assign(root / examples.REFERENCE, True):
            page.analyze()
    elif kind == "cabinet":
        owner.show_page(3)
        owner.cabinet.load_path(root / examples.ERRORS)
    else:
        open_local(owner, root)


def launch(owner):
    gallery = Gallery(owner)
    if gallery.exec() == QDialog.Accepted:
        activate(owner, gallery.kind)
