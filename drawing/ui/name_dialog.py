# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用户主动请求时才显示发送预览。接口、模型和凭证不写入配置文件、工作簿或日志。"""

from __future__ import annotations

import json
import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from desktop_style import Choice, button, field, label, labeled, layout
from drawing.naming.offline import BATCH, choices
from drawing.naming.provider import Config, safe_rows

from .local_files import LocalFiles


class ProviderDialog(QDialog):
    def __init__(self, parent, items, config: Config, selection=None, *, folder=None, offline=None):
        super().__init__(parent)
        self.setWindowTitle("AI 辅助补名")
        self.resize(695, min(665, self.screen().availableGeometry().height() - 55))
        self.config = config
        self.rows = safe_rows(items[:240])
        self.selection = safe_rows((selection or [])[:240])
        self.selected = []
        panel = layout(self, vertical=True, margin=18, gap=10)
        head = layout()
        head.addWidget(label("AI 辅助补名", "heading"))
        self.mode = Choice()
        self.mode.addItems(["本机小模型", "已有 AI 服务"])
        prefer_local = not config.model if offline is None else offline
        self.mode.setCurrentIndex(0 if prefer_local else 1)
        head.addWidget(self.mode)
        head.addStretch()
        self.address_status = label("", "tag")
        head.addWidget(self.address_status)
        panel.addLayout(head)
        self.files = LocalFiles(self, folder)
        panel.addWidget(self.files)
        self.service = QWidget()
        connection = layout(self.service, vertical=True, gap=6)
        panel.addWidget(self.service)
        self.endpoint = field("例如 http://127.0.0.1:8080/v1", 500)
        self.endpoint.setText(config.base_url)
        connection.addLayout(labeled("兼容 Chat Completions 的接口地址", self.endpoint))
        row = layout()
        self.model = field("服务中可用的模型名称", 180)
        self.model.setText(config.model)
        self.key = field("本机服务可留空", 512)
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setText(config.api_key)
        row.addLayout(labeled("模型", self.model), 1)
        row.addLayout(labeled("API 密钥 · 仅本次打开期间可用", self.key), 1)
        connection.addLayout(row)
        self.schema = QCheckBox("使用 JSON Schema 约束每行名称（需服务支持）")
        self.schema.setChecked(config.structured)
        connection.addWidget(self.schema)
        text = label(
            "只发送下方预览的未采纳行和固定板件词表，每轮最多 240 行。服务商可能按量计费。密钥不会写入文件。",
            "note",
            wrap=True,
        )
        connection.addWidget(text)
        tools = layout()
        self.scope = Choice()
        self.scope.addItem("当前筛选", False)
        if self.selection:
            self.scope.addItem("仅选中行", True)
            self.scope.setCurrentIndex(1)
        tools.addWidget(self.scope)
        self.limit = Choice()
        self.batch = Choice()
        for size in [4, 8, 12, 24]:
            self.batch.addItem(f"{size} 行 / 次", size)
        self.batch.setCurrentIndex(max(0, self.batch.findData(config.batch)))
        self.num = label("", "detail")
        tools.addWidget(self.limit)
        tools.addWidget(self.batch)
        tools.addStretch()
        tools.addWidget(self.num)
        panel.addLayout(tools)
        self.table = QTableWidget(0, 5)
        self.table.setAccessibleName("本次请求的数据。悬停行号查看 JSON")
        self.table.setHorizontalHeaderLabels(["行号", "长 × 宽 × 厚（mm）", "数量", "处理线索", "本机"])
        self.table.verticalHeader().hide()
        self.table.setMinimumHeight(80)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        for i, width in ((0, 80), (1, 177), (2, 62), (4, 67)):
            self.table.setColumnWidth(i, width)
        panel.addWidget(self.table, 1)
        self.rendered = None
        panel.addWidget(label("模型仅能返回候选名称。结果不会自动勾选或覆盖现有名称。", "note", wrap=True))
        actions = layout()
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        self.submit = button("发送并获取建议", self.send, "primary")
        actions.addWidget(self.submit)
        panel.addLayout(actions)
        self.endpoint.textEdited.connect(self.key.clear)
        self.endpoint.textChanged.connect(self.refresh)
        self.scope.currentIndexChanged.connect(self.change_scope)
        self.limit.currentIndexChanged.connect(self.refresh)
        self.batch.currentIndexChanged.connect(self.refresh)
        self.mode.currentIndexChanged.connect(self.refresh)
        self.files.changed.connect(self.refresh)
        self.change_scope()

    @property
    def local_inference(self):
        return self.mode.currentIndex() == 0

    def change_scope(self, *_):
        self.active = self.selection if self.scope.currentData() else self.rows
        self.limit.blockSignals(True)
        self.limit.clear()
        for size in sorted({min(len(self.active), n) for n in (12, 24, 60, 120, 240)}):
            self.limit.addItem(f"前 {size} 行", size)
        self.limit.blockSignals(False)
        self.refresh()

    def refresh(self, *_):
        self.selected = self.active[: self.limit.currentData()]
        local_engine = self.local_inference
        if local_engine:
            self.service.hide()
            self.files.show()
        else:
            self.files.hide()
            self.service.show()
        self.batch.setVisible(not local_engine)
        self.submit.setText("在本机生成建议" if local_engine else "发送并获取建议")
        self.submit.setEnabled(bool(self.selected) and (not local_engine or self.files.ready))
        current = (local_engine, self.selected)
        if self.rendered != current:
            self.preview_rows(local_engine)
            self.rendered = current
        if local_engine:
            n = sum(bool(choices(r)) for r in self.selected)
            self.num.setText(
                f"将处理 {n} 行  ·  跳过 {len(self.selected) - n} 行  ·  {math.ceil(n / BATCH)} 批"
            )
            self.address_status.setText("本机离线 · 不联网")
            return
        self.num.setText(
            f"共 {len(self.selected)} 行  ·  {math.ceil(len(self.selected) / self.batch.currentData())} 次请求"
        )
        try:
            local = Config(self.endpoint.text().strip(), "").local
        except ValueError:
            local = False
        self.address_status.setText("本机接口" if local else "远程接口 · 确认后发送")

    def preview_rows(self, local):
        """用操作员能直接核对的列显示准确的请求内容。原始图纸文字从不出现在表内。"""
        self.table.setRowCount(len(self.selected))
        self.table.setColumnHidden(4, not local)
        for i, row in enumerate(self.selected):
            size = " × ".join("—" if v is None else str(v) for v in row["mm"])
            state = "处理" if choices(row) else "跳过"
            values = (row["id"], size, str(row["qty"] or "—"), "、".join(row["hints"]) or "—", state)
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if j in (0, 2, 4):
                    cell.setTextAlignment(Qt.AlignCenter)
                cell.setToolTip(json.dumps(row, ensure_ascii=False) if j == 0 else value)
                if j == 4:
                    cell.setForeground(QColor("#127561" if state == "处理" else "#997045"))
                self.table.setItem(i, j, cell)
        self.table.scrollToTop()

    def send(self):
        if self.local_inference:
            if not self.files.ready:
                return
            if not any(choices(row) for row in self.selected):
                QMessageBox.information(
                    self,
                    "线索不足",
                    "本次选择中没有能可靠约束名称的线索。可更换筛选范围或添加已命名的表格作参考。",
                )
                return
            self.accept()
            return
        config = Config(
            self.endpoint.text().strip(),
            self.model.text().strip(),
            self.key.text().strip(),
            self.config.timeout,
            self.batch.currentData(),
            self.schema.isChecked(),
        )
        try:
            config.endpoint()
        except ValueError as exc:
            QMessageBox.warning(self, "请检查接口设置", str(exc))
            return
        self.config = config
        self.accept()
