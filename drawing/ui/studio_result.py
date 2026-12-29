# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""面向使用者的图面、来源和实测记录。所有外来文字均按纯文本处理。"""

from __future__ import annotations

import base64
import binascii

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QCheckBox,
    QDialog,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QSizePolicy,
    QSlider,
    QTabWidget,
    QTextBrowser,
    QWidget,
)

from desktop_style import button, frame, label, layout
from drawing.assistant.session import _CAPTIONS, MODES
from drawing.millwork.knowledge import FIELDS

from .studio_dialogs import open_local

STAGES = {
    **_CAPTIONS,
    "approve_and_draw": "本人确认后另存整套图",
    "measure_dwg": "在 AutoCAD 中重新打开并逐件测量",
}
ORIGIN = {
    "text": "本次要求",
    "reference": "图纸",
    "materials": "用料",
    "knowledge": "知识库",
    "draft": "草稿",
}


def feature(section, name):
    item = FIELDS.get(section, {}).get(name)
    return item.title if item else name


def picture(data):
    pixmap = QPixmap()
    try:
        if data and data.get("mime") in {"image/png", "image/jpeg"} and len(data.get("data", "")) <= 240000:
            pixmap.loadFromData(base64.b64decode(data["data"], validate=True))
    except (KeyError, TypeError, binascii.Error):
        pass
    return pixmap


class Thumbnail(QAbstractButton):
    """在卡片内尽量铺满几何包围框。放大时保留原始的完整图面。"""

    def __init__(self, pixmap, preview):
        super().__init__()
        self.picture = pixmap
        self.bounds = QRectF(pixmap.rect())
        if preview and preview.get("box"):
            x, y, right, top = preview["box"]
            w, h = max(1, right - x), max(1, top - y)
            scale = min((pixmap.width() - 40) / w, (pixmap.height() - 40) / h)
            visible = max(95, h * scale + 64)
            if visible < self.bounds.height():
                inset = (self.bounds.height() - visible) / 2
                self.bounds.adjust(0, inset, 0, -inset)
        # 普通按钮的全局样式会在 polish 时把图面压到一行文字的高度。
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("放大查看图面")
        self.setToolTip("放大查看，支持滚轮缩放")

    def sizeHint(self):
        return QSize(360, 198)

    def minimumSizeHint(self):
        return QSize(100, 198)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        bounds = QRectF(self.rect())
        target = QRectF()
        target.setSize(self.bounds.size().scaled(bounds.size(), Qt.KeepAspectRatio))
        target.moveCenter(bounds.center())
        painter.drawPixmap(target, self.picture, self.bounds)
        if self.hasFocus():
            painter.setPen(QColor("#74CDB4"))
            painter.drawRoundedRect(bounds.adjusted(1, 1, -1, -1), 7, 7)


class Viewer(QGraphicsView):
    def __init__(self, pixmap):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.scene().addPixmap(pixmap).setTransformationMode(Qt.SmoothTransformation)
        self.setBackgroundBrush(QColor("#142131"))
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setAccessibleName("图面预览，滚轮缩放，拖动查看")

    def fit(self):
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

    def zoom(self, factor):
        if 0.05 <= self.transform().m11() * factor <= 24:
            self.scale(factor, factor)

    def wheelEvent(self, event):
        self.zoom(1.2 if event.angleDelta().y() > 0 else 1 / 1.2)
        event.accept()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.fit)


class CabinetPreview(QWidget):
    """用需求检查得到的整柜模型演示门扇和分格。和局部 DXF 回读严格分开。"""

    def __init__(self, unit, sample_count):
        from drawing.millwork.plan import fmt

        from .canvas3d import Canvas

        super().__init__()
        body = layout(self, vertical=True, margin=12, gap=9)
        panels = unit.structure.assembly.panels
        row = unit.row
        size = " × ".join(fmt(row[key]) for key in ("width", "depth", "height"))
        body.addWidget(label(f"{unit.key}  整柜方案    {size} mm   ·   {len(panels)} 件", "lead", wrap=True))
        body.addWidget(
            label(
                f"按需求推演的宽、深、高和装配关系。当前局部试画只复测了 {sample_count} 件。"
                if sample_count
                else "按需求推演的装配关系，尚未完成局部复测。",
                "detail",
                wrap=True,
            )
        )
        self.canvas = Canvas()
        self.canvas.show_doors = True
        self.canvas.set_data(panels, {})
        body.addWidget(self.canvas, 1)
        bar = layout()
        self.doors = QCheckBox("显示柜门")
        self.doors.setChecked(True)
        self.angle = QSlider(Qt.Horizontal)
        self.angle.setRange(0, 90)
        self.angle.setAccessibleName("整柜方案开门角度")
        self.angle_text = label("开门 0°", "small")
        self.angle_text.setMinimumWidth(64)
        if any(p.hinge for p in panels):
            self.doors.toggled.connect(self.update_door)
            self.angle.valueChanged.connect(self.update_door)
            bar.addWidget(self.doors)
            bar.addWidget(self.angle_text)
            bar.addWidget(self.angle, 1)
        else:
            bar.addStretch()
        bar.addWidget(button("复位", self.reset_view, "flat"))
        body.addLayout(bar)

    def update_door(self, *_):
        self.canvas.show_doors = self.doors.isChecked()
        self.angle.setEnabled(self.canvas.show_doors)
        self.canvas.swing = self.angle.value()
        self.angle_text.setText(f"开门 {self.canvas.swing}°")
        self.canvas.invalidate()

    def reset_view(self):
        self.doors.setChecked(True)
        self.angle.setValue(0)
        self.canvas.reset_camera()


class Gallery(QDialog):
    def __init__(self, owner, result, *, show_plan=False):
        super().__init__(owner)
        self.setWindowTitle("查看图面")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setObjectName("studioDialog")
        screen = self.screen().availableGeometry()
        self.resize(min(screen.width() - 48, 1050), min(screen.height() - 72, 760))
        body = layout(self, vertical=True, gap=10, margin=15)
        self.views = QTabWidget()
        self.views.setObjectName("studioTabs")
        for name, title in (("preview", "图纸预览"), ("reference_image", "参考图片")):
            image = picture(result.get(name))
            if not image.isNull():
                self.views.addTab(Viewer(image), title)
        draft = result.get("design", {}).get("draft")
        code = result.get("job", {}).get("owner")
        self.cabinet = None
        if code and draft:
            from drawing.millwork.plan import plan_house

            from .wood_sketch import WallSketch

            plan = plan_house(draft)
            unit = next((u for u in plan.units if u.key == code), None)
            if plan.brief.ready and unit:
                if unit.section == "cabinets" and unit.structure:
                    sample_count = result.get("sample", {}).get("verification", {}).get("measured_pieces", 0)
                    self.cabinet = CabinetPreview(unit, sample_count)
                    self.views.addTab(self.cabinet, "整柜方案")
                    if show_plan:
                        self.views.setCurrentWidget(self.cabinet)
                location = WallSketch()
                location.display(plan, code)
                self.views.addTab(location, "墙面定位")
        body.addWidget(self.views, 1)
        bottom = layout()
        self.hint = label("", "note", wrap=True)
        bottom.addWidget(self.hint, 1)
        self.controls = [
            button("缩小", lambda: self.views.currentWidget().zoom(0.8)),
            button("放大", lambda: self.views.currentWidget().zoom(1.25)),
            button("适合窗口", lambda: self.views.currentWidget().fit()),
        ]
        for action in self.controls:
            bottom.addWidget(action)
        self.views.currentChanged.connect(self.change_page)
        self.change_page()
        bottom.addWidget(button("关闭", self.accept, "primary"))
        body.addLayout(bottom)

    def change_page(self):
        current = self.views.currentWidget()
        for action in self.controls:
            action.setVisible(isinstance(current, Viewer))
        self.hint.setText(
            "滚轮缩放，拖动平移。精确尺寸请查看实测记录。"
            if isinstance(current, Viewer)
            else "拖动旋转，右键平移，滚轮缩放。双击可恢复视角。"
            if current is self.cabinet
            else "高亮框标出本次试画构件在墙面上的位置。"
        )


def details(result):
    design = result.get("design", {})
    review = result.get("review", {})
    sample = result.get("sample", {})
    check = design.get("check", {}) or result.get("brief", {}).get("check", {})
    lines = [result.get("message", "")]
    for entry in check.get("components", []):
        lines.append(f"{entry['id']}   ·   {entry['wall']}   ·   {entry['pieces']} 件")
    for info in check.get("issues", []):
        lines.append(f"〔{info['level']}〕{info['message']}")
    if check.get("more"):
        lines.append("此处展示首批问题。请按房间分开核对，或通过 MCP 分页查看。")
    for info in review.get("issues", []):
        lines.append(f"〔{info['level']}〕图元 {info.get('handle') or '全图'}    {info['message']}")
    if review.get("more"):
        lines.append(f"本页列出前 {len(review['issues'])} 条，共 {review['issue_count']} 条。")
    if review.get("unchecked_types"):
        lines.append("未展开检查的对象    " + "、".join(review["unchecked_types"]))
    if review.get("types"):
        lines.append("图元统计    " + "  ·  ".join(f"{name} {n}" for name, n in review["types"].items()))
    if review.get("parts"):
        data = review["parts"]
        lines.append(
            f"逐件轮廓    {data.get('measured', 0)} 件" + ("，一致" if data["matches"] else "，有差异")
        )
        lines.extend(data.get("errors", ()))
        lines.extend(f"{x['code']}    {'、'.join(x['fields'])}" for x in data.get("changes", []))
    if result.get("appearance"):
        lines.append("参考图观察    " + result["appearance"])
    for key in ("preview", "reference_image"):
        data = result.get(key, {})
        if data.get("skipped"):
            lines.append("预览省略    " + "、".join(f"{k} {v}" for k, v in data["skipped"].items()))
    for source in (design, review, result.get("preview", {}), result.get("reference_image", {})):
        if source.get("scope"):
            lines.append(source["scope"])
    if result.get("preview_warning"):
        lines.append(result["preview_warning"])
    yield "核对结果", lines
    if sample.get("parts"):
        proof = []
        for row in sample["parts"]:
            formula = " × ".join(f"{v:g}" for v in row["formula_mm"])
            measured = " × ".join(f"{v:g}" for v in row["measured_mm"])
            proof.append(
                f"{row['code']}   {row['name']}\n计划   {formula} mm   ·   {row['quantity']} 件\n"
                f"实测   {measured} mm   ·   {row['measured_count']} 件"
            )
        yield "板件实测", proof
    if result.get("audit"):
        audit = result["audit"]
        yield (
            "交叉核验",
            [f"{k}    {v}" for k, v in audit.get("summary", {}).items()]
            + [
                f"差异 {audit['total']} 项，错误 {audit['error_count']} 项。请打开交叉核验工作簿查看全部明细。"
            ],
        )
    if design:
        evidence = []

        def describe(f):
            key = feature(f["section"], f["field"])
            return f"{f['code'] or '项目'}   {key}    {f['value']}    ·    {f['location']}"

        if design.get("applied"):
            evidence += ["本次采用的经验"] + [describe(f) for f in design["applied"]]
        evidence.append(
            f"共 {design['evidence_count']} 项依据，图中另有 {design['ignored_entities']} 个图元未作为尺寸依据。"
        )
        evidence.extend(
            ORIGIN.get(f["source"], "资料") + "    " + describe(f)
            for f in design.get("evidence", [])
            if f["source"] != "knowledge"
        )
        if design.get("more"):
            evidence.append("这里只列出首批依据。可在 MCP 用本次 design_id 和 offset 继续核对。")
        yield "资料与经验", evidence
    steps = [f"{i}    {STAGES.get(event, event)}" for i, event in enumerate(result.get("events", []), 1)]
    if result.get("model"):
        model = result["model"]
        steps.append(f"{model['model']}    ·    本轮已请求 {model['calls']} 次")
        if model["usage_responses"]:
            steps.append(
                f"有 {model['usage_responses']} 次返回用量，共输入 {model['input_tokens']}、输出 {model['output_tokens']} tokens。"
            )
        else:
            steps.append("模型服务没有返回用量。")
    else:
        steps.append("本轮仅使用本机工具。")
    if result.get("initial_job"):
        steps.append("补标前版本    " + result["initial_job"]["folder"])
    if result.get("job"):
        steps.append("本次成果    " + result["job"]["folder"])
    yield "处理记录", steps


class EvidenceDialog(QDialog):
    def __init__(self, owner, turn):
        super().__init__(owner)
        self.setObjectName("studioDialog")
        self.setWindowTitle("核对详情")
        self.resize(690, min(590, self.screen().availableGeometry().height() - 70))
        body = layout(self, vertical=True, margin=18)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("studioTabs")
        for title, lines in [*details(turn.result), ("原始要求", [turn.prompt])]:
            page = QTextBrowser()
            page.setObjectName("evidence")
            page.setOpenLinks(False)
            page.setPlainText("\n\n".join(lines))
            self.tabs.addTab(page, title)
        body.addWidget(self.tabs, 1)
        bar = layout()
        bar.addStretch()
        bar.addWidget(button("关闭", self.accept, "primary"))
        body.addLayout(bar)


def popup(view):
    # 预览窗归长期存在的工作台管理，刷新对话卡片不会销毁正在执行的窗口。
    view.setAttribute(Qt.WA_DeleteOnClose)
    view.exec()


def readable(text, style="answerText"):
    control = label(text, style, wrap=True)
    control.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
    control.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return control


def request_row(turn):
    area = QWidget()
    line = layout(area, gap=0)
    line.addStretch(1)
    panel = frame("bubble")
    body = layout(panel, vertical=True, margin=(17, 11, 17, 12), gap=5)
    names = [MODES.get(turn.mode, "校样确认"), turn.files.title(), turn.files.materials]
    name = "   ·   ".join(n for n in names if n)
    body.addWidget(readable(name, "soft"))
    if turn.text:
        body.addWidget(readable(turn.text))
    line.addWidget(panel, 4)
    return area


class ResultCard(QFrame):
    def __init__(self, studio, turn, *, current=False):
        super().__init__()
        self.setObjectName("answer")
        self.studio = studio
        self.setEnabled(not studio.busy)
        self.turn = turn
        data = turn.result
        body = layout(self, vertical=True, margin=(19, 15, 19, 14), gap=10)
        heading = layout()
        phase = data["phase"]
        caution = phase in {"待补充", "待复核", "未完成", "已停止"}
        heading.addWidget(label(phase, "statusAlert" if caution else "statusLight"))
        heading.addStretch()
        pixmap = picture(data.get("preview") or data.get("reference_image"))
        if not pixmap.isNull():
            self.view = Thumbnail(pixmap, data.get("preview"))
            self.view.clicked.connect(lambda: popup(Gallery(studio, data)))
            heading.addWidget(button("放大图面", self.view.click, "flat", "search"))
        draft = data.get("design", {}).get("draft") or {}
        if data.get("sample", {}).get("verification", {}).get("matches"):
            if any(r["id"] == data["job"]["owner"] for r in draft.get("cabinets", [])):
                heading.addWidget(
                    button("看整柜", lambda: popup(Gallery(studio, data, show_plan=True)), "flat", "cube")
                )
            heading.addWidget(button("试画板件", self.assembly, "flat"))
        self.detail = button("核对详情", lambda: popup(EvidenceDialog(studio, turn)), "flat", "checks")
        heading.addWidget(self.detail)
        body.addLayout(heading)
        body.addWidget(readable(data["message"]))
        for question in data.get("questions", []):
            if question != data["message"]:
                body.addWidget(readable("•   " + question, "detail"))
        if data.get("opinion"):
            body.addWidget(readable("独立审查    " + data["opinion"]["note"], "detail"))
        if data.get("appearance"):
            body.addWidget(readable("参考图观察    " + data["appearance"], "detail"))
        if data.get("preview_warning"):
            body.addWidget(readable(data["preview_warning"], "note"))
        design = data.get("design", {})
        stats = []
        if design.get("applied"):
            rules = design["applied"]
            names = "、".join(feature(r["section"], r["field"]) for r in rules[:5])
            stats.append(f"已采用 {design['applied_count']} 项做法    {names}")
        if verify := data.get("sample", {}).get("verification"):
            stats.append(
                f"重新打开图纸核对    {verify['measured_pieces']} 件    ·    {verify['dimensions']} 处标注"
            )
        elif audit := data.get("audit"):
            summary = audit["summary"]
            stats.append(
                f"DXF {summary['DXF件数']} 件    ·    DWG {summary['DWG件数']} 件    ·    {summary['尺寸标注']} 处尺寸"
            )
        elif review := data.get("review"):
            stats.append(
                f"{review['entities']} 个图元    ·    {review['dimensions']} 处标注    ·    可补 {review['additions']} 处"
            )
            stats.extend(
                f"{'图元 ' + p['handle'] if p.get('handle') else '全图'}    {p['message']}"
                for p in review.get("issues", [])[:3]
            )
        for row in stats:
            body.addWidget(readable(row, "soft"))
        if not pixmap.isNull():
            tile = frame("snapshot")
            layout(tile, margin=3).addWidget(self.view)
            body.addWidget(tile)
        actions = layout(gap=7)
        self.approve = None
        if turn.mode != "approve":
            actions.addWidget(button("编辑要求", lambda: studio.edit_turn(turn), "bare"))
        if data.get("job", {}).get("folder"):
            actions.addWidget(button("成果目录", lambda: open_local(studio, turn.folder), "flat", "folder"))
            if data["job"]["folder"].startswith("局部试画_"):
                actions.addWidget(
                    button("校样 PDF", lambda: open_local(studio, lambda: turn.file(proof=True)), "flat")
                )
            else:
                actions.addWidget(button("打开 DXF", lambda: open_local(studio, turn.file), "flat"))
                if data["job"]["folder"].startswith("全屋出图_"):
                    actions.addWidget(button("打开 DWG", lambda: open_local(studio, turn.dwg), "flat"))
                    actions.addWidget(button("核验表", lambda: open_local(studio, turn.checks), "flat"))
        actions.addStretch()
        if current and turn.can_approve:
            self.approve = button("确认出整套图", lambda: studio.approve(turn), "primary")
            actions.addWidget(self.approve)
        elif turn.approved:
            actions.addWidget(label("已出整套图", "good"))
        elif (
            current
            and data.get("review", {}).get("additions")
            and not data["review"]["errors"]
            and (not data["review"]["managed"] and not turn.files.source.lower().endswith(".dwg"))
        ):
            actions.addWidget(button("去补标", lambda: studio.follow_sketch(turn, "complete"), "primary"))
        elif current and data.get("job", {}).get("folder", "").startswith("绘图草案_"):
            actions.addWidget(button("继续绘制", lambda: studio.follow_sketch(turn, "draw"), "primary"))
        body.addLayout(actions)

    def assembly(self):
        """按本轮试画版本回读装配和板件。此入口不能代为确认。"""
        from .sample_view import SampleDialog
        from .save_job import SaveJob

        if self.studio.busy:
            return
        view = SaveJob(
            self.studio, self.turn.assembly, caption="正在核对试画文件与板件…", failure="未能回读试画"
        ).run()
        if view is not None:
            popup(SampleDialog(self.studio, view))
