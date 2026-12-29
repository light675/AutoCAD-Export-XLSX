# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""模型配置、当次资料授权和独立的人工校样。"""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

from PySide6.QtCore import QRegularExpression, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QRegularExpressionValidator
from PySide6.QtWidgets import QCheckBox, QDialog, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton

from desktop_style import Choice, button, field, label, labeled, layout
from drawing.ai_transport import Config, ProviderError
from drawing.assistant.model import DEEPSEEK_MODEL, DEEPSEEK_URL
from drawing.assistant.session import MODES


def is_deepseek(config):
    return urlsplit(config.endpoint()).hostname == "api.deepseek.com"


def open_local(owner, path):
    """路径来自已核对的本机文件或项目固定目录，不解释模型返回的任意链接。"""
    try:
        target = path() if callable(path) else path
        if not target.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
            raise OSError
    except (KeyError, ValueError, OSError):
        QMessageBox.warning(owner, "没有打开", "找不到原来的文件，或系统没有可用的打开方式。请检查项目目录。")


def end_row(dialog, panel, title, action=None):
    bar = layout()
    bar.addStretch()
    bar.addWidget(button("取消", dialog.reject, "bare"))
    primary = button(title, action or dialog.accept, "primary")
    bar.addWidget(primary)
    panel.addLayout(bar)
    for control in dialog.findChildren(QPushButton):
        control.setAutoDefault(False)
    return primary


class ModelSettings(QDialog):
    def __init__(self, owner, current):
        super().__init__(owner)
        self.setObjectName("studioDialog")
        self.setWindowTitle("模型设置")
        self.setMinimumWidth(450)
        self.config = current
        panel = layout(self, vertical=True, margin=23, gap=14)
        panel.addWidget(label("选择对话方式", "h2"))
        self.kind = Choice()
        self.kind.addItems(["仅在本机处理", "DeepSeek V4.1 Flash", "其他兼容服务"])
        panel.addWidget(self.kind)
        self.description = label("", "detail", wrap=True)
        panel.addWidget(self.description)
        self.host = field("https://…/v1 或本机回环地址", 500)
        self.model = field("输入接口支持的模型名称", 180)
        self.secret = field("仅保留在当前窗口", 1024)
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setInputMethodHints(Qt.ImhSensitiveData | Qt.ImhNoPredictiveText)
        self.inputs = []
        for title, edit in (("服务地址", self.host), ("模型名称", self.model), ("API 密钥", self.secret)):
            line = labeled(title, edit)
            self.inputs.append((line.itemAt(0).widget(), edit))
            panel.addLayout(line)
        self.key_source = label("", "note", wrap=True)
        self.key_source.hide()
        panel.addWidget(self.key_source)
        self.error = label("", "warning", wrap=True)
        self.error.hide()
        panel.addWidget(self.error)
        self.submit = end_row(self, panel, "应用", self.save)
        official = current and current.base_url.rstrip("/") in {
            DEEPSEEK_URL.rstrip("/"),
            "https://api.deepseek.com",
        }
        self.kind.setCurrentIndex(0 if not current else 1 if official else 2)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.host.textChanged.connect(lambda: self.secret.clear())
        self.secret.textChanged.connect(lambda: self.key_source.hide())
        self.refresh()
        if current:
            self.host.setText(current.base_url)
            self.model.setText(current.model)
            self.secret.setText(current.api_key)
            self.show_key_source()

    def show_key_source(self):
        name = "DEEPSEEK_API_KEY" if self.kind.currentIndex() == 1 else "CAD_EXPORT_AI_KEY"
        from_env = bool(self.secret.text()) and self.secret.text() == os.getenv(name, "")
        self.key_source.setText(f"已从环境变量 {name} 载入密钥。请核对服务地址。")
        self.key_source.setVisible(from_env)

    def refresh(self):
        index = self.kind.currentIndex()
        self.error.hide()
        self.description.setText(
            (
                "可在本机试画、审查和补标，不需要密钥。复杂的自然语言绘制可接入模型。",
                "使用 DeepSeek 官方接口。每次发送前可以核对文字、资料范围和图片权限。密钥不写入历史记录或磁盘。",
                "使用兼容 Chat Completions 的地址。更换服务会清空密钥，远程服务需要 HTTPS。",
            )[index]
        )
        for title, edit in self.inputs:
            title.setVisible(bool(index))
            edit.setVisible(bool(index))
        self.host.setReadOnly(index == 1)
        self.secret.clear()
        if index == 1:
            self.host.setText(DEEPSEEK_URL)
            self.model.setText(os.getenv("DEEPSEEK_MODEL", "").strip() or DEEPSEEK_MODEL)
            self.secret.setText(os.getenv("DEEPSEEK_API_KEY", ""))
        elif index == 2:
            initial = Config.environment()
            self.host.setText(initial.base_url)
            self.model.setText(initial.model)
            self.secret.setText(initial.api_key)
        self.show_key_source()
        self.adjustSize()

    def save(self):
        options = None
        if self.kind.currentIndex():
            address = DEEPSEEK_URL if self.kind.currentIndex() == 1 else self.host.text().strip()
            options = Config(address, self.model.text().strip(), self.secret.text().strip(), timeout=90)
            try:
                options.endpoint()
                if not options.local and not options.api_key:
                    raise ProviderError("请填写密钥，或选择仅在本机处理。")
            except ProviderError as exc:
                self.error.setText(str(exc))
                self.error.show()
                return
        self.config = options
        self.accept()

    def done(self, result):
        self.secret.clear()
        super().done(result)


class Consent(QDialog):
    def __init__(self, owner, config, request):
        super().__init__(owner)
        self.setObjectName("studioDialog")
        self.setWindowTitle("核对本次资料")
        self.resize(570, 520)
        layout_box = layout(self, vertical=True, margin=22, gap=12)
        layout_box.addWidget(label("这次会发送哪些内容？", "h2"))
        host = urlsplit(config.endpoint()).netloc
        layout_box.addWidget(label(f"{config.model}   ·   {host}", "lead", wrap=True))
        files = getattr(getattr(owner, "chat", None), "files", None)
        project = files.root.name if files and files.root else "绘图项目（发送后创建）"
        scope = [f"{MODES[request.mode]}   ·   {project}"]
        if request.source:
            scope.append("图纸    " + request.source)
        if request.materials:
            scope.append("用料表    " + request.materials)
            rules = "已采用的规范和偏好" if request.use_knowledge else "仅已采用的规范"
            scope.append(f"构件    {request.owner or '按需求选择'}   ·   知识库    {rules}")
        else:
            scope.append("知识库    本轮不套用木作规则")
        self.scope = label("\n".join(scope), "detail", wrap=True)
        self.scope.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout_box.addWidget(self.scope)
        self.text = QPlainTextEdit(request.text)
        self.text.setReadOnly(True)
        self.text.setAccessibleName("本次要求全文")
        self.text.setMinimumHeight(80)
        layout_box.addWidget(self.text, 1)
        layout_box.addWidget(
            label(
                "除上述文字外，模型可能收到所选构件的尺寸、用料、问题和实测摘要。原始 CAD、表格文件、校样 PDF 和确认码不会上传。每轮最多请求 6 次，服务可能收费。",
                "detail",
                wrap=True,
            )
        )
        self.images = QCheckBox("另允许发送参考图片和图面预览")
        self.images.setToolTip("图面上可见的文字也会随缩略图一起发送。")
        layout_box.addWidget(self.images)
        layout_box.addWidget(
            label("图片中可见的项目名、标注等内容也可能传出。此选择仅对本轮有效。", "note", wrap=True)
        )
        self.allow = end_row(self, layout_box, "同意并发送")


class Approval(QDialog):
    def __init__(self, owner, turn):
        super().__init__(owner)
        self.setObjectName("studioDialog")
        self.setWindowTitle("核对试画校样")
        self.setMinimumWidth(484)
        body = layout(self, vertical=True, margin=23, gap=12)
        job = turn.result["job"]
        total = turn.result["design"]["check"].get("total_pieces")
        body.addWidget(label("确认这次试画", "h2"))
        body.addWidget(
            label(
                f"试画为 {job['owner']} 的 {job['count']} 件，整套预计 {total} 件。"
                "请打开校样末页核对方案、尺寸与用料。确认后会调用本机 AutoCAD，另存整套 DXF、DWG 和核验表。",
                "detail",
                wrap=True,
            )
        )
        body.addWidget(
            button("打开本次校样 PDF", lambda: open_local(self, lambda: turn.file(proof=True)), "", "file")
        )
        self.name = field("填写实际核对人的姓名", 64)
        self.code = field("校样末页的 8 位数字，可保留中间空格", 16)
        self.code.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9 -]{0,16}"), self))
        self.code.setEchoMode(QLineEdit.Password)
        self.code.setInputMethodHints(Qt.ImhDigitsOnly | Qt.ImhSensitiveData)
        body.addLayout(labeled("确认人", self.name))
        body.addLayout(labeled("校样码", self.code))
        self.checked = QCheckBox("我已核对这份校样，同意在本机生成并复测整套图。")
        body.addWidget(self.checked)
        body.addWidget(label("此处不会调用对话模型。加工前仍须复尺并核对工艺。", "note", wrap=True))
        self.submit = end_row(self, body, "生成整套图")
        self.checked.toggled.connect(self.update_button)
        self.name.textChanged.connect(self.update_button)
        self.code.textChanged.connect(self.update_button)
        self.update_button()

    def digits(self):
        return re.sub(r"[ -]", "", self.code.text())

    def update_button(self):
        self.submit.setEnabled(
            bool(
                self.checked.isChecked()
                and self.name.text().strip()
                and re.fullmatch(r"[0-9]{8}", self.digits())
            )
        )
