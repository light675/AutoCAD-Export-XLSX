# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在调用对话模型前展示本批数据和目的地。仅在当前窗口中保存配置。"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import QCheckBox, QDialog, QLineEdit, QMessageBox, QPlainTextEdit

from desktop_style import button, field, label, labeled, layout
from drawing.ai_transport import Config


class ModelRequest(QDialog):
    def __init__(self, parent, config: Config, title: str, purpose: str, data: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(720, min(680, self.screen().availableGeometry().height() - 55))
        self.config = config
        panel = layout(self, vertical=True, margin=17, gap=9)
        top = layout()
        top.addWidget(label(title, "h2"))
        top.addStretch()
        self.status = label("", "tag")
        top.addWidget(self.status)
        panel.addLayout(top)
        self.endpoint = field("http://127.0.0.1:8080/v1", 500)
        self.endpoint.setText(config.base_url)
        panel.addLayout(labeled("兼容 Chat Completions 的接口地址", self.endpoint))
        row = layout()
        self.model = field("模型名称", 180)
        self.model.setText(config.model)
        self.key = field("密钥仅用于本次会话", 512)
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setText(config.api_key)
        row.addLayout(labeled("模型", self.model), 1)
        row.addLayout(labeled("API 密钥", self.key), 1)
        panel.addLayout(row)
        self.schema = QCheckBox("约束 JSON 返回格式（服务需支持 JSON Schema）")
        self.schema.setChecked(config.structured)
        panel.addWidget(self.schema)
        self.hint = label(purpose, "note", wrap=True)
        panel.addWidget(self.hint)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("本次将发送的资料")
        self.preview.setPlainText(data)
        self.preview.setMinimumHeight(60)
        panel.addWidget(self.preview, 1)
        self.yes = QCheckBox("我已核对资料和地址，同意本次发送。服务商可能按量计费。")
        panel.addWidget(self.yes)
        row = layout()
        row.addStretch()
        row.addWidget(button("取消", self.reject, "flat"))
        self.send = button("发送本次资料", self.accept, "primary", "run")
        row.addWidget(self.send)
        panel.addLayout(row)
        self.yes.toggled.connect(self.send.setEnabled)
        self.endpoint.textChanged.connect(self.key.clear)
        for control in (self.endpoint, self.model, self.key):
            control.textChanged.connect(self.refresh)
        self.schema.toggled.connect(self.refresh)
        self.send.setEnabled(False)
        self.refresh()

    def current(self):
        return replace(
            self.config,
            base_url=self.endpoint.text().strip(),
            model=self.model.text().strip(),
            api_key=self.key.text(),
            structured=self.schema.isChecked(),
            timeout=max(90, self.config.timeout),
        )

    def refresh(self, *_):
        self.yes.setChecked(False)
        try:
            local = self.current().local
            self.status.setText("本机接口" if local else "外部接口")
        except ValueError:
            self.status.setText("检查地址")

    def accept(self):
        if not self.yes.isChecked():
            return
        try:
            config = self.current()
            config.endpoint()
        except ValueError as exc:
            QMessageBox.warning(self, "请检查接口", str(exc))
            return
        self.config = config
        super().accept()
