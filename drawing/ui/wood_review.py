# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把本次成品交给经授权的 MCP 客户端或一个现有的模型服务复核。"""

from __future__ import annotations

from functools import partial
from pathlib import Path

from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMenu, QMessageBox

from desktop_style import button
from drawing.millwork.assistant import batches, request_review, review_workspace
from drawing.millwork.evidence import checked_feedback, read_feedback
from drawing.millwork.inspection import inspect_pair
from drawing.millwork.workflow import DRAWING_DWG, DRAWING_DXF, review_pair

from .model_request import ModelRequest
from .save_job import SaveJob
from .tasks import ReaderJob


class ReviewActions:
    def __init__(self, page):
        self.page = page
        self.client = ReaderJob(page, "正在分批复核图纸。取消将放弃本轮全部意见。")
        self.client.completed.connect(self.finish)
        self.control = button("AI 复核")
        menu = QMenu(self.control)
        menu.addAction("交给 MCP 客户端", self.prepare_workspace)
        menu.addAction("查找本套图的复核意见", self.find)
        menu.addAction("导入 MCP 复核意见", self.open_feedback)
        menu.addAction("使用现有 AI 服务", self.request)
        menu.addSeparator()
        self.latest = menu.addAction("查看最近的逐项意见", self.preview)
        self.report = menu.addAction("打开最近的 AI 复核目录", self.browse)
        self.control.setMenu(menu)
        self.reset()

    def reset(self):
        self.client.stop()
        self.product = None
        self.inflight = None
        self.last_directory = None
        self.workspace = None
        self.last_review = None
        self.latest.setEnabled(False)
        self.report.setEnabled(False)

    def browse(self):
        if self.product:
            self.page.browse(self.product.folder)

    def prepare_workspace(self):
        from .mcp_setup import Connection

        w = self.page
        if not w.product:
            return
        accepted = QMessageBox.question(
            w,
            "准备专用复核目录",
            "将在输出目录内新建一个 AI 工作区，仅复制这套 DXF 和 DWG。图面可能有项目名称。"
            "创建后可核对授权范围和连接配置，程序不会自动连接外部服务。继续吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if accepted != QMessageBox.Yes:
            return
        target = SaveJob(
            w, review_workspace, w.product.folder, w.owner.output, caption="复制本次成品图并逐份校验…"
        ).run()
        if target:
            self.workspace = self.last_directory = target
            Connection(w, target, review=True).exec()

    def preview(self):
        if self.last_review:
            from .wood_feedback import FeedbackDialog

            popup = FeedbackDialog(self.page, *self.last_review, preview=False)
            popup.exec()
            popup.deleteLater()

    def find(self):
        from drawing.millwork.find_reviews import find_reviews

        w = self.page
        if not w.product:
            return
        root = w.product.folder
        result = SaveJob(
            w,
            find_reviews,
            root,
            w.owner.output,
            self.workspace,
            caption="查找复核意见，重新测量本套 DXF 和 DWG…",
        ).run()
        if not result:
            return
        audit, matches = result
        if not matches:
            reason = "找到的意见与本次实测不匹配或内容不完整。" if audit else "没有找到已完成的复核意见。"
            QMessageBox.information(
                w,
                "未找到对应意见",
                reason
                + "\n请检查 MCP 是否已提交完整结果。其他目录或较早的意见可点「导入 MCP 复核意见」，也可直接拖入 AI复核意见.json。",
            )
            return
        chosen = matches[0]
        if len(matches) > 1:
            labels = [f"{i}    {item.label}" for i, item in enumerate(matches, 1)]
            text, ok = QInputDialog.getItem(
                w, "选择复核意见", "找到多份与本套图纸匹配的意见，请选择一份查看。", labels, 0, False
            )
            if not ok:
                return
            chosen = matches[labels.index(text)]
        self.last_directory = chosen.path.parent
        files = root / DRAWING_DXF, root / DRAWING_DWG
        self.save(chosen.review.payload(), files, w.owner.output, audit)

    def open_feedback(self):
        folder = self.last_directory or self.page.owner.output
        path, _ = QFileDialog.getOpenFileName(
            self.page, "选择 MCP 成果目录中的 AI复核意见.json", str(folder), "复核意见 (*.json)"
        )
        if path:
            self.import_file(Path(path))

    def import_file(self, path):
        w = self.page
        if not w.product:
            return
        try:
            data = read_feedback(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(w, "无法读取复核意见", str(exc))
            return
        root = w.product.folder
        files = root / DRAWING_DXF, root / DRAWING_DWG
        audit = SaveJob(w, inspect_pair, *files, caption="检查原始成品与 MCP 意见是否对应…").run()
        if audit:
            self.last_directory = path.parent
            self.save(data, files, w.owner.output, audit)

    def request(self):
        w = self.page
        if not w.product:
            return
        root = w.product.folder
        files = root / DRAWING_DXF, root / DRAWING_DWG
        audit = SaveJob(w, inspect_pair, *files, caption="重新打开 DWG，实测轮廓与装配实体…").run()
        if not audit:
            return
        try:
            groups = batches(audit)
        except ValueError as exc:
            QMessageBox.warning(w, "无法提交", str(exc))
            return
        dialog = ModelRequest(
            w,
            w.model_config,
            "AI 逐项复核",
            f"将发送以下 {len(audit.items)} 个板号，共 {len(groups)} 次请求。含板名、尺寸、件数和三维位置。"
            "不含项目表单、原始文件或算法结论。请核对资料和服务商。",
            "\n\n".join(b.text for b in groups),
        )
        approved = dialog.exec() == QDialog.Accepted
        w.model_config = dialog.config
        dialog.deleteLater()
        if approved:
            self.inflight = (root, files, w.owner.output, audit)
            self.client.start(partial(request_review, consent=True), w.model_config, audit)

    def finish(self, review):
        w = self.page
        if not self.inflight or not w.product or w.product.folder != self.inflight[0]:
            return
        _, files, out, audit = self.inflight
        self.inflight = None
        self.save(review, files, out, audit)

    def save(self, review, files, out, audit):
        from .wood_feedback import FeedbackDialog

        w = self.page
        try:
            opinion = checked_feedback(audit, review)
        except ValueError as exc:
            QMessageBox.warning(w, "意见与成品不匹配", str(exc))
            return
        popup = FeedbackDialog(w, audit, opinion)
        approved = popup.exec() == QDialog.Accepted
        popup.deleteLater()
        if not approved:
            return
        operation = partial(review_pair, *files, out, review=review, include_project=True)
        result = SaveJob(w, operation, caption="核对复核板号和图纸版本，写入独立报告…").run()
        if not result:
            return
        self.show_review(result, audit, opinion)
        QMessageBox.information(
            w,
            "复核表已另存",
            f"{result.folder}\n\n结果未覆盖原核验表。请检查程序差异、未覆盖项和模型给出的具体理由。",
        )

    def show_review(self, result, audit, opinion):
        w = self.page
        self.product = result
        self.last_review = (audit, opinion)
        self.latest.setEnabled(True)
        self.report.setEnabled(True)
        q = result.verification
        w.report.setText(
            f"程序差异 {q['差异']} 条   /   AI 待核 {q['AI待核']} 条   /   结论冲突 {q['结论冲突']} 条"
        )
        w.final_info.setText(
            f"AI 意见 {q['AI意见']} 条    无法核验 {q['无法核验']} 处    图面差异 {q['图面差异']} 处"
        )
