# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""仅用新建的虚构项目，从窗口实际操作三种模式，检查窄屏和截图。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QPushButton

from desktop_app import Window, make_app
from drawing.files import checksum
from drawing.ui.sample_view import SampleDialog
from drawing.ui.studio_dialogs import Approval, ModelSettings
from drawing.ui.studio_knowledge import Library
from drawing.ui.studio_result import EvidenceDialog, Gallery


@contextmanager
def cad_diagnostics(root):
    """记录虚构样例的失败环节。保留真实调用、异常与返回值，不记录参数、路径或确认内容。"""
    from drawing.mcp import millwork
    from drawing.millwork import native

    evidence = {"jobs": []}
    original_run = native.run_hidden
    original_deliver = millwork.deliver

    def record():
        (root / "cad-steps.json").write_text(json.dumps(evidence, indent=2), encoding="utf8")

    def traced_run(args, folder, timeout):
        code = original_run(args, folder, timeout)
        evidence["jobs"].append(
            {
                "save": (folder / "model.dxf").exists(),
                "exit": code,
                "dwg": (folder / "whole.dwg").is_file(),
                "measurement": (folder / "inspection.tsv").is_file(),
                "assembly": (folder / "result.dxf").is_file(),
            }
        )
        record()
        return code

    def traced_deliver(*args, **kwargs):
        try:
            return original_deliver(*args, **kwargs)
        except Exception as exc:
            evidence["failure"] = {
                "type": type(exc).__name__,
                "errno": getattr(exc, "errno", None),
                "winerror": getattr(exc, "winerror", None),
                "stack": [
                    [Path(frame.filename).name, frame.name, frame.lineno]
                    for frame in traceback.extract_tb(exc.__traceback__)[-12:]
                ],
            }
            record()
            raise

    with patch.object(native, "run_hidden", traced_run), patch.object(millwork, "deliver", traced_deliver):
        yield


def fonts():
    """Qt 离屏插件在部分 Windows 环境没有系统字体。仅注册本机字体，不随软件分发。"""
    if QFontDatabase.families():
        return
    system = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisb.ttf", "seguisym.ttf"):
        font = system / name
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--autocad",
        action="store_true",
        help="仅对本次新建的虚构样例，以测试人员身份演练校样确认和真实 AutoCAD 另存复测",
    )
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1] / ".phase1-cache" / ("studio-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print("run", root.name, flush=True)
    tempfile.tempdir = str(root)
    app = make_app([])
    fonts()
    errors = []

    def fail(kind, value, tb):
        errors.append(kind.__name__)
        traceback.print_exception(kind, value, tb)

    sys.excepthook = fail
    window = Window(root / "练习", root / "company.json", load_company=False)
    window.setAttribute(Qt.WA_DontShowOnScreen)
    window.resize(1260, 840)
    window.show()
    studio = window.studio
    box = studio.composer
    report = {"synthetic": True, "screens": {}, "flows": []}

    def events(ms=70):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        app.processEvents()
        if errors:
            raise RuntimeError("窗口事件异常 " + ", ".join(errors))

    def shot(name, widget=window, size=None):
        if size:
            widget.resize(*size)
        widget.show()
        events()
        pixmap = widget.grab()
        if not pixmap.save(str(root / (name + ".png"))):
            raise OSError("截图保存失败")
        row = [widget.width(), widget.height()]
        if widget is window:
            row += [studio.feed.horizontalScrollBar().maximum(), studio.feed.verticalScrollBar().maximum()]
            if studio.isVisible() and row[2]:
                raise ValueError(f"{name} 对话越出窗口")
            if studio.isVisible() and studio.cards and hasattr(studio.cards[-1], "view"):
                view = studio.cards[-1].view
                report.setdefault("preview_sizes", {})[name] = [view.width(), view.height()]
                if view.height() < 160 or view.width() < 320:
                    raise ValueError(f"{name} 图面预览被压缩")
        report["screens"][name] = row
        print(name, *row, flush=True)
        if widget is not window:
            widget.close()
            widget.deleteLater()
            events(10)

    def submit():
        previous = len(studio.chat.turns)
        if not box.send.isEnabled():
            raise ValueError("发送被禁用 " + studio.notice.text())
        box.send.click()
        deadline = time.monotonic() + 90
        if not studio.busy:
            raise ValueError(studio.notice.text())
        while studio.busy and time.monotonic() < deadline:
            events(30)
        events(120)
        if studio.busy or len(studio.chat.turns) != previous + 1:
            raise RuntimeError("本轮未返回 " + studio.notice.text())
        turn = studio.chat.turns[-1]
        data = turn.result
        report["flows"].append({"phase": data["phase"], "steps": data["events"], "mode": turn.mode})
        print(data["phase"], data["events"], data["message"], flush=True)
        if data.get("model"):
            raise ValueError("练习必须离线")
        return turn

    shot("home")
    shot("small", size=(790, 420))
    shot("medium", size=(950, 620))
    window.nav[1].click()
    shot("export-small", size=(795, 480))
    shot("export", size=(1260, 840))
    window.sources.sample.click()
    shot("export-file")
    window.nav[0].click()
    studio.welcome.demo.click()
    shot("demo")
    project = studio.chat.files.root
    if not project:
        raise RuntimeError(studio.notice.text() or "练习没有生成")
    ref, bom = project / studio.chat.files.source, project / studio.chat.files.materials
    originals = [checksum(p) for p in (ref, bom)]
    if args.autocad:
        # 仅固定本次自建样板的随机测试输入，不读取实际校样码，不接受外部目录或试画。
        from drawing.millwork import workflow

        with patch.object(workflow.secrets, "randbelow", return_value=189376):
            turn = submit()
    else:
        turn = submit()
    shot("proof")
    if not turn.can_approve or not turn.file(proof=True).is_file():
        raise ValueError("没有得到可检查的试画")
    shot("details", EvidenceDialog(studio, turn))
    shot("preview", Gallery(studio, turn.result))
    turn.checked_sample(current=True)
    plan_dialog = Gallery(studio, turn.result, show_plan=True)
    plan = plan_dialog.cabinet
    if not plan or plan_dialog.views.currentWidget() is not plan:
        raise ValueError("没有打开整柜方案")
    plan.angle.setValue(65)
    if len(plan.canvas.panels) != 14 or plan.canvas.swing != 65:
        raise ValueError("整柜方案或柜门演示异常")
    report["planned_panels"] = len(plan.canvas.panels)
    shot("cabinet", plan_dialog)
    sample = turn.assembly()
    if not sample.measured or len(sample.boards) != turn.result["job"]["count"]:
        raise ValueError("回读的三维板件数与试画不符")
    report["assembly"] = len(sample.boards)
    scene = SampleDialog(studio, sample)
    scene.spread.setValue(18)
    shot("assembly", scene)
    shot("approve", Approval(studio, turn))
    shot("library", Library(studio, project))
    shot("model", ModelSettings(studio, None))
    shot("proof-small", size=(790, 420))
    studio.feed.verticalScrollBar().setValue(studio.feed.verticalScrollBar().maximum())
    shot("proof-action")
    window.resize(1260, 840)
    if args.autocad:

        def approve_fixture(code):
            def fill():
                dialog = app.activeModalWidget()
                if not isinstance(dialog, Approval):
                    raise RuntimeError("测试校样确认框未出现")
                dialog.name.setText("虚构样板测试")
                dialog.code.setText(code)
                dialog.checked.setChecked(True)
                dialog.submit.click()

            QTimer.singleShot(20, fill)
            studio.cards[-1].approve.click()
            deadline = time.monotonic() + 850
            while studio.busy and time.monotonic() < deadline:
                events(75)
            events(120)
            if studio.busy:
                raise RuntimeError("校样复测未退出")

        if not project.resolve().is_relative_to(root.resolve()) or studio.config:
            raise RuntimeError("演练只能在本次虚构项目中离线运行")
        approve_fixture("88888888")
        if turn.approved or "确认码" not in studio.notice.text() or not studio.cards[-1].approve.isEnabled():
            raise ValueError("错误确认码没有被正常拦截。" + studio.notice.text())
        report["bad_code_rejected"] = True
        with cad_diagnostics(root):
            approve_fixture("0018 9376")
        delivered = studio.chat.turns[-1]
        if not turn.approved or delivered.result["phase"] != "整套已复测":
            raise ValueError("没有完成整套交付。" + studio.notice.text() + delivered.result["message"])
        if (
            delivered.result["events"] != ["approve_and_draw", "measure_dwg"]
            or delivered.result["audit"]["total"]
        ):
            raise ValueError("独立复测有差异")
        report["delivered"] = delivered.result["audit"]["summary"]
        report["artifacts"] = {
            p.name: checksum(p) for p in (delivered.file(), delivered.dwg(), delivered.checks())
        }
        print("AutoCAD", report["delivered"], flush=True)
        shot("delivery")
        shot("audit", EvidenceDialog(studio, delivered))
    studio.new.click()
    studio.welcome.example.click()
    turn = submit()
    shot("sketch")
    if not turn.file().exists() or turn.result["review"]["dimensions"] < 2:
        raise ValueError("草图没有完成复测")
    studio.new.click()
    box.modes["review"].click()
    studio.attach([ref])
    review = submit()
    shot("review")
    if review.result["phase"] != "已审查":
        raise ValueError("审查异常")
    action = next(b for b in studio.cards[-1].findChildren(QPushButton) if b.text() == "去补标")
    action.click()
    events()
    if studio.chat.mode != "complete":
        raise ValueError("补标入口失效")
    done = submit()
    shot("complete")
    if not done.file().exists() or done.result["review"]["additions"]:
        raise ValueError("补标不完整")
    studio.new.click()
    studio.attach([ref, bom])
    box.prompt.setPlainText("做2扇门")
    missing = submit()
    shot("question")
    if missing.result["phase"] != "待补充" or not studio.chat.context or box.send.isEnabled():
        raise ValueError("补充要求状态异常")
    box.prompt.setPlainText("每格3层板，首扇铰链左")
    answer = submit()
    shot("answer")
    if not answer.can_approve or len(studio.chat.turns) != 2:
        raise ValueError("追问未恢复")
    report["unchanged"] = originals == [checksum(p) for p in (ref, bom)]
    if not report["unchanged"]:
        raise ValueError("原件发生变化")
    report["conversations"] = studio.history.count()
    window.close()
    events()
    (root / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    print("ok", root.name, flush=True)


if __name__ == "__main__":
    main()
