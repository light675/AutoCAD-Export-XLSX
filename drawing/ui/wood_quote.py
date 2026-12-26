# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""成品转报价的确认窗口。只从本次需求书读取项目，价格不跨客户复用。"""

from collections import Counter
from functools import partial

from PySide6.QtWidgets import QDialog, QGridLayout, QMessageBox

from desktop_forms import Settings
from desktop_style import Choice, button, field, label, layout
from drawing.millwork.quotation import UNITS, groups, quote_delivery, verified
from quote_data import WOOD_GROUPS

from .save_job import SaveJob


class EstimateDialog(QDialog):
    def __init__(self, page):
        super().__init__(page)
        self.setWindowTitle("全屋出图 · 转为内部报价")
        self.setMinimumWidth(510)
        self.rates = {}
        self.inputs = {}
        plan, job = page.plan, page.product
        box = layout(self, vertical=True, margin=18, gap=9)
        project = plan.project
        box.addWidget(label(f"{project['title']}    /    {project['revision']}", "lead", wrap=True))
        text = " · ".join(
            filter(
                None,
                [
                    project.get("company"),
                    project.get("customer"),
                    f"{len(plan.pieces)} 项，共 {plan.count} 件",
                ],
            )
        )
        box.addWidget(label(text, "detail", wrap=True))
        table = QGridLayout()
        table.setContentsMargins(0, 4, 0, 0)
        table.setHorizontalSpacing(16)
        for col, title in enumerate(("构件大类", "总件数", "计价单位", "单价（元）")):
            table.addWidget(label(title, "detail"), 0, col)
        table.setColumnStretch(2, 2)
        table.setColumnStretch(3, 3)
        counts = Counter()
        owners = groups(plan)
        for p in plan.pieces:
            counts[owners[p.owner]] += p.measure.quantity
        for name in WOOD_GROUPS:
            if name not in counts:
                continue
            i = len(self.inputs) + 1
            unit = Choice()
            unit.addItems(UNITS)
            price = field("留空待定", 16)
            unit.setAccessibleName(name + "计价单位")
            price.setAccessibleName(name + "单价")
            self.inputs[name] = (unit, price)
            table.addWidget(label(name), i, 0)
            table.addWidget(label(str(counts[name])), i, 1)
            table.addWidget(unit, i, 2)
            table.addWidget(price, i, 3)
        box.addLayout(table)
        box.addWidget(label("米按板件长度计价，平方按长 × 宽计价。填 0 表示免费。", "detail", wrap=True))
        feedback = page.ai_review.last_review
        fresh = feedback or (page.latest_check and (page.latest_check[1], None))
        if not verified(plan, job, fresh[0] if fresh else None):
            status = "双路核验不完整或有差异，全部列为待核。"
        elif feedback:
            status = "超原板和 AI 有异议的板件先待核，暂不计入总价。"
        else:
            status = "本次未带入 AI 意见，超出原板的板件先待核。"
        box.addWidget(label(status, "detail", wrap=True))
        if page.owner.offers is not None and page.owner.offers.source:
            box.addWidget(
                label("将切换客户报价预览。当前预览的未保存资料会清空，原文件保留。", "detail", wrap=True)
            )
        actions = layout()
        actions.addStretch()
        actions.addWidget(button("取消", self.reject, "flat"))
        self.generate = button("生成内部报价", self.create, "primary", "sheet")
        actions.addWidget(self.generate)
        box.addLayout(actions)

    def create(self):
        try:
            self.rates = {
                k: (unit.currentText(), Settings.decimal(price, k + "单价") if price.text().strip() else None)
                for k, (unit, price) in self.inputs.items()
            }
        except ValueError as exc:
            QMessageBox.warning(self, "请检查单价", str(exc))
            return
        self.accept()


def to_offer(page):
    if not page.product or not page.plan:
        return
    dialog = EstimateDialog(page)
    accepted = dialog.exec() == QDialog.Accepted
    dialog.deleteLater()
    if not accepted:
        return
    measurement = page.latest_check[1] if page.latest_check and not page.ai_review.last_review else None
    task = partial(
        quote_delivery,
        page.product.folder,
        page.owner.output,
        rates=dialog.rates,
        brief_id=page.product.brief_id,
        feedback=page.ai_review.last_review,
        measurement=measurement,
    )
    estimate = SaveJob(page, task, caption="核实成品与报价范围…", steps=True).run()
    if estimate:
        page.owner.show_page(5)
        page.owner.offers.load_path(estimate.path, estimate.project)
