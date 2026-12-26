# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""桌面版显式启停本机接口。随机令牌只存于本次运行的内存中。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QCheckBox, QLineEdit, QMessageBox, QWidget

from desktop_style import Choice, button, field, label, labeled, layout


class ApiCard(QWidget):
    changed = Signal(str)

    def __init__(self):
        super().__init__()
        self.service = None
        panel = layout(self, vertical=True, gap=10)
        panel.addWidget(
            label(
                "仅允许本机程序使用。启动时生成新令牌，停止或退出软件即失效。默认关闭，不会更改公司和客户资料。",
                "note",
                wrap=True,
            )
        )
        address = layout()
        self.port = field("端口", 5)
        self.port.setText("8765")
        self.port.setMaximumWidth(95)
        self.port.setToolTip("填写 0 可自动选择空闲端口。")
        self.url = field("启动后显示访问地址")
        self.url.setReadOnly(True)
        self.url.setClearButtonEnabled(False)
        self.power = button("启动接口", self.toggle, "primary")
        address.addLayout(labeled("端口", self.port))
        address.addLayout(labeled("本机服务地址", self.url), 1)
        address.addWidget(self.power, 0, Qt.AlignBottom)
        panel.addLayout(address)
        modes = layout(gap=7)
        self.ai = QCheckBox("同时允许客户端请求 AI 补名")
        modes.addWidget(self.ai)
        self.mode = Choice()
        self.mode.addItems(["本机模型包", "已有服务 · 读取环境变量"])
        self.mode.setEnabled(False)
        self.ai.toggled.connect(self.mode.setEnabled)
        modes.addWidget(self.mode)
        modes.addStretch()
        panel.addLayout(modes)
        self.auth = QWidget()
        block = layout(self.auth, vertical=True, gap=8)
        token = layout()
        self.key = field("仅本次有效", 180)
        self.key.setAccessibleName("本机 Bearer 令牌")
        self.key.setReadOnly(True)
        self.key.setClearButtonEnabled(False)
        self.key.setEchoMode(QLineEdit.Password)
        self.reveal = QCheckBox("显示令牌")
        self.reveal.toggled.connect(self.show_key)
        token.addWidget(label("令牌", "field"))
        token.addWidget(self.key, 1)
        token.addWidget(self.reveal)
        block.addLayout(token)
        self.tip = label("", "note", wrap=True)
        block.addWidget(self.tip)
        panel.addWidget(self.auth)
        self.auth.hide()

    def show_key(self, visible):
        self.key.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)
        if visible:
            self.key.selectAll()
        else:
            self.key.deselect()

    def toggle(self):
        if self.service:
            self.stop()
            return
        from drawing.api.server import Service
        from drawing.naming.offline import LocalModel
        from drawing.naming.provider import Config

        try:
            if not self.port.text().isascii() or not self.port.text().isdigit():
                raise ValueError("请填写本机端口，填 0 可自动分配。")
            model = None
            if self.ai.isChecked():
                if self.mode.currentIndex() == 0:
                    model = LocalModel.environment()
                    model.validate()
                    message = "本次允许持有令牌的程序调用本机 Qwen3 模型。仅处理确认过的行号、尺寸、件数和固定线索。继续吗？"
                else:
                    model = Config.environment()
                    model.endpoint()
                    message = (
                        f"本次接口允许持有令牌的程序向 {model.base_url} 请求模型 {model.model}。"
                        "只允许已确认的行号、尺寸、件数和固定提示词。远程模型可能计费。继续吗？"
                    )
                if (
                    QMessageBox.question(
                        self, "启用模型请求", message, QMessageBox.Yes | QMessageBox.No, QMessageBox.No
                    )
                    != QMessageBox.Yes
                ):
                    return
            self.service = Service(int(self.port.text()), model=model).start()
        except (ValueError, OSError, RuntimeError) as exc:
            QMessageBox.warning(
                self,
                "接口未启动",
                "端口可能已占用，试试填 0 自动分配。" if isinstance(exc, OSError) else str(exc),
            )
            return
        self.url.setText(self.service.url)
        self.key.setText(self.service.token)
        self.port.setEnabled(False)
        self.ai.setEnabled(False)
        self.mode.setEnabled(False)
        self.power.setText("停止接口")
        self.auth.show()
        self.tip.setText(
            "客户端添加 Authorization: Bearer <令牌> 请求头，可读取 /v1/health 和 /v1/openapi.json。请勿将令牌发给他人。"
        )
        self.changed.emit(f"API · {self.service.port}" + (" · AI" if model else ""))

    def stop(self):
        if not self.service:
            return
        self.service.close()
        self.service = None
        self.url.clear()
        self.key.clear()
        self.reveal.setChecked(False)
        self.auth.hide()
        self.port.setEnabled(True)
        self.ai.setEnabled(True)
        self.ai.setChecked(False)
        self.power.setText("启动接口")
        self.changed.emit("默认离线处理")
