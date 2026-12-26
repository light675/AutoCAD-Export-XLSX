# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""显示 stdio 配置和每个授权范围。只生成配置文本，不修改用户的 AI 客户端。"""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QFileDialog, QMessageBox, QPlainTextEdit

from desktop_style import button, field, label, layout
from drawing.mcp.workspace import Workspace, configuration


class Connection(QDialog):
    def __init__(self, parent, output, *, review=False):
        super().__init__(parent)
        self.setWindowTitle("AI 成品复核" if review else "AI 对话与 MCP 接入")
        self.review = review
        self.resize(660, 630)
        box = layout(self, vertical=True, margin=18, gap=9)
        box.addWidget(label("连接支持 MCP 的 AI 客户端", "h2"))
        box.addWidget(
            label(
                "已准备两份图纸副本。复核须允许本机 DWG 处理，保存报告还需允许新建成果。如需核对板名、实体坐标和图面，请同时允许返回详情。"
                if review
                else "选择一个专用文件夹，只放本次愿意给 AI 使用的资料。客户端按需启动本机程序，不需要开放网络端口。",
                "detail",
                wrap=True,
            )
        )
        line = layout()
        self.path = field("请选择专用工作区", 2048)
        self.path.setReadOnly(True)
        self.path.setClearButtonEnabled(False)
        self.path.setText(str(output if review else Path(output) / "AI工作区"))
        self.path.setToolTip(self.path.text())
        line.addWidget(self.path, 1)
        if not review:
            line.addWidget(button("选择目录", self.choose, "", "folder"))
        box.addLayout(line)
        self.write = QCheckBox("允许新建成果文件夹和副本，用于需求书、试画、正式出图及导出")
        self.dwg = QCheckBox("允许调用本机 DWG 读取器和 AutoCAD 独立进程")
        self.details = QCheckBox("允许查图元、坐标、图中文字、板名和需求正文，可能含客户信息")
        for control in (self.write, self.dwg, self.details):
            control.toggled.connect(self.refresh)
            box.addWidget(control)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setAccessibleName("MCP 配置 JSON")
        self.code.setStyleSheet('font-family:Consolas,"Microsoft YaHei UI";font-size:13px;padding:7px;')
        box.addWidget(self.code, 1)
        box.addWidget(
            label(
                (
                    "先复制配置到支持 MCP 的客户端，重新连接后再复制复核指令。"
                    if review
                    else "将配置粘贴到 AI 客户端并重新连接，选择“全屋木作需求访谈”。"
                )
                + "默认可见文件名、构件编号、尺寸、数量、规则提示和统计。云端客户端可能把工具结果发给模型提供方。",
                "note",
                wrap=True,
            )
        )
        bottom = layout()
        bottom.addWidget(button("关闭", self.reject, "flat"))
        if review:
            bottom.addWidget(button("复制复核指令", self.copy_task, "flat", "copy"))
        bottom.addStretch()
        bottom.addWidget(
            button("复制 MCP 配置" if review else "准备目录并复制配置", self.copy, "primary", "copy")
        )
        box.addLayout(bottom)
        self.refresh()

    def copy_task(self):
        from drawing.millwork.assistant import INSTRUCTIONS

        QApplication.clipboard().setText(INSTRUCTIONS)
        QMessageBox.information(self, "已复制复核指令", "先在客户端确认已连接本次工作区，再粘贴指令。")

    def refresh(self):
        data = configuration(
            self.path.text(),
            write=self.write.isChecked(),
            dwg=self.dwg.isChecked(),
            details=self.details.isChecked(),
        )
        self.code.setPlainText(json.dumps(data, ensure_ascii=False, indent=2))

    def choose(self):
        path = QFileDialog.getExistingDirectory(
            self, "选择专用 AI 工作区", str(Path(self.path.text()).parent)
        )
        if path:
            self.path.setText(path)
            self.refresh()

    def copy(self):
        if self.review and not (self.write.isChecked() and self.dwg.isChecked()):
            QMessageBox.information(
                self, "权限不足", "出具复核表需要同时允许 DWG 处理和新建成果。也可手动复制上方只读配置。"
            )
            return
        folder = Path(self.path.text())
        try:
            folder.mkdir(parents=True, exist_ok=True)
            Workspace(folder)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法使用该目录", str(exc))
            return
        QApplication.clipboard().setText(self.code.toPlainText())
        QMessageBox.information(
            self, "已复制", "可在支持本机 stdio 的客户端中添加此配置。修改权限后请重新复制并重连。"
        )


def connection_dialog(parent, output):
    Connection(parent, output).exec()
