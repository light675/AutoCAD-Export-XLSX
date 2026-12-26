# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用户主动请求时才显示发送预览。接口、模型和凭证不写入配置文件、工作簿或日志。"""

from __future__ import annotations

import json
import math

from PySide6.QtWidgets import QCheckBox, QDialog, QLineEdit, QMessageBox, QPlainTextEdit

from desktop_style import Choice, button, field, label, labeled, layout
from drawing.naming.provider import Config, safe_rows


class ProviderDialog(QDialog):
    def __init__(self, parent, items, config: Config, selection=None):
        super().__init__(parent)
        self.setWindowTitle("AI 辅助补名")
        self.resize(660, min(695, self.screen().availableGeometry().height() - 45))
        self.config = config
        self.rows = safe_rows(items[:240])
        self.selection = safe_rows((selection or [])[:240])
        self.selected = []
        panel = layout(self, vertical=True, margin=18, gap=10)
        head = layout()
        head.addWidget(label("AI 辅助补名", "heading"))
        head.addStretch()
        self.address_status = label("", "tag")
        head.addWidget(self.address_status)
        panel.addLayout(head)
        self.endpoint = field("例如 http://127.0.0.1:8080/v1", 500)
        self.endpoint.setText(config.base_url)
        panel.addLayout(labeled("兼容 Chat Completions 的接口地址", self.endpoint))
        row = layout()
        self.model = field("服务中可用的模型名称", 180)
        self.model.setText(config.model)
        self.key = field("本机服务可留空", 512)
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setText(config.api_key)
        row.addLayout(labeled("模型", self.model), 1)
        row.addLayout(labeled("API 密钥 · 仅本次打开期间可用", self.key), 1)
        panel.addLayout(row)
        self.schema = QCheckBox("使用 JSON Schema 约束每行名称（需服务支持）")
        self.schema.setChecked(config.structured)
        panel.addWidget(self.schema)
        text = label(
            "只发送下方预览的未采纳行和固定板件词表，每轮最多 240 行。服务商可能按量计费。密钥不会写入文件。",
            "note",
            wrap=True,
        )
        panel.addWidget(text)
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
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("实际发送的逐行数据")
        self.preview.setMinimumHeight(70)
        panel.addWidget(self.preview, 1)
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
        self.change_scope()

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
        self.num.setText(
            f"共 {len(self.selected)} 行  ·  {math.ceil(len(self.selected) / self.batch.currentData())} 次请求"
        )
        self.preview.setPlainText("\n".join(json.dumps(r, ensure_ascii=False) for r in self.selected))
        try:
            local = Config(self.endpoint.text().strip(), "").local
        except ValueError:
            local = False
        self.address_status.setText("本机接口" if local else "远程接口 · 确认后发送")

    def send(self):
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
