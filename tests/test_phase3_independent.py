# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""第三阶段桌面验收用例。Delta 编写，Astra 调整测试等待、样例及关闭预检断言。"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _write_millwork_project(
    folder: Path,
    *,
    dxf_name: str,
    csv_name: str,
    room: str,
    cabinets: list[tuple[str, int, int, int, int, int, int]],
    thickness: int = 18,
) -> tuple[Path, Path]:
    """在指定目录生成完全虚构的木作立面 DXF 和用料 CSV。"""
    import ezdxf
    from ezdxf import zoom

    folder.mkdir(parents=True, exist_ok=True)
    doc = ezdxf.new("R2018", units=4)
    m = doc.modelspace()
    doc.layers.add("墙面 W01", color=8)
    m.add_lwpolyline([(0, 0), (3600, 0), (3600, 2650), (0, 2650)], close=True, dxfattribs={"layer": "墙面 W01"})
    doc.layers.add("项目说明", color=7)
    m.add_text(
        f"项目名称 虚构{room}验证，需求版次 T01，尺寸依据 方案",
        height=55,
        dxfattribs={"layer": "项目说明"},
    ).set_placement((0, 2850))
    m.add_text(
        f"墙面 W01，房间 {room}，墙面位置 左墙，前方净空 2800",
        height=44,
        dxfattribs={"layer": "项目说明"},
    ).set_placement((0, 2720))
    csv_lines = ["构件编号,材质,板厚(mm),背板厚,原板长,原板宽"]
    for idx, (cid, x, w, h, depth, dividers, gap) in enumerate(cabinets):
        layer = f"柜体 {cid}"
        doc.layers.add(layer, color=(idx % 5) + 1)
        m.add_lwpolyline(
            [(x, 0), (x + w, 0), (x + w, h), (x, h)],
            close=True,
            dxfattribs={"layer": layer},
        )
        m.add_text(
            f"柜体 {cid}，深 {depth}，竖隔板数 {dividers}，门缝 {gap}",
            height=42,
            dxfattribs={"layer": "项目说明"},
        ).set_placement((x, 2500 - idx * 90))
        csv_lines.append(f"{cid},浅橡木,{thickness},9,2800,1220")
    zoom.extents(m, factor=1.1)
    dxf_path = folder / dxf_name
    csv_path = folder / csv_name
    doc.saveas(dxf_path)
    csv_path.write_text("\n".join(csv_lines) + "\n", encoding="utf-8-sig")
    return dxf_path, csv_path


def _write_plain_rect_dxf(path: Path, width: float = 1100.0, height: float = 640.0) -> Path:
    import ezdxf

    doc = ezdxf.new("R2018", units=4)
    doc.layers.add("轮廓", color=3)
    doc.modelspace().add_lwpolyline(
        [(0, 0), (width, 0), (width, height), (0, height)],
        close=True,
        dxfattribs={"layer": "轮廓"},
    )
    doc.saveas(path)
    return path


def _write_cutlist_dxf(path: Path) -> Path:
    import ezdxf

    doc = ezdxf.new("R2018", units=4)
    doc.layers.add("图框", color=7)
    m = doc.modelspace()
    m.add_lwpolyline([(0, 0), (3000, 0), (3000, 2000), (0, 2000)], close=True, dxfattribs={"layer": "图框"})
    m.add_text("下单日期：2026.12.20", dxfattribs={"insert": (100, 2040), "height": 20})
    m.add_text("客户姓名：测试客户乙", dxfattribs={"insert": (900, 2040), "height": 20})
    lines = [
        "S01 侧板 2100*560*18=2",
        "S02 层板 764*520*18=3",
        "S03 背板 2060*764*9=1",
        '55" TV(1280×720)',
    ]
    for i, text in enumerate(lines):
        m.add_text(text, dxfattribs={"insert": (120, 1600 - i * 80), "height": 25})
    doc.saveas(path)
    return path


class _LoopbackModelServer:
    """严格绑定 127.0.0.1 的本地 OpenAI 协议桩，绝不产生任何外部网络流量。"""

    def __init__(self):
        self.requests: list[dict] = []
        self.mode = "ask_user"
        self.status_code = 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                outer.requests.append({"path": self.path, "body": payload})
                if outer.status_code != 200:
                    body = json.dumps({"error": {"message": "service unavailable"}}).encode("utf-8")
                    self.send_response(outer.status_code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                tool_name = "ask_user"
                arguments = json.dumps({"question": "请补充台面离地高度后再继续绘制。"}, ensure_ascii=False)
                response = {
                    "id": "chatcmpl-local-stub",
                    "object": "chat.completion",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_stub_1",
                                        "type": "function",
                                        "function": {"name": tool_name, "arguments": arguments},
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 42, "completion_tokens": 18, "total_tokens": 60},
                }
                body = json.dumps(response, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@unittest.skipUnless(find_spec("PySide6"), "桌面版测试需要安装 requirements-desktop.txt")
class Phase3IndependentDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from desktop_app import QApplication, make_app

        cls.app = QApplication.instance() or make_app()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QMessageBox

        from desktop_app import Qt, Window

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = self.root / "输出成果"
        self.profile = self.root / "profile" / "company.json"
        self.w = Window(self.output, self.profile, load_company=False)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.resize(1260, 840)
        self.unexpected = []

        def dismiss_unexpected():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                self.unexpected.append(dialog.windowTitle())
                dialog.reject()

        # 不让未预料到的消息框永久卡住无人值守测试。命中时明确判失败。
        self.watcher = QTimer(self.w)
        self.watcher.timeout.connect(dismiss_unexpected)
        self.watcher.start(100)
        self.w.show()
        self.pump(30)
        self.addCleanup(self._safe_close)

    def _safe_close(self):
        studio = self.w.studio
        if studio.busy:
            studio.worker.requestInterruption()
            self.wait_studio_idle(timeout=20)
        if self.w.jobs.active:
            self.w.jobs.cancel()
            self.wait_jobs_idle(timeout=20)
        if self.w.wood:
            self.w.wood.dirty = False
        self.w.close()
        self.pump(20)
        self.watcher.stop()
        self.assertEqual(self.unexpected, [])

    def pump(self, ms: int = 30):
        from PySide6.QtCore import QEventLoop, QTimer

        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        self.app.processEvents()

    def wait_jobs_idle(self, timeout: float = 65.0):
        deadline = time.monotonic() + timeout
        while self.w.jobs.active and time.monotonic() < deadline:
            self.pump(30)
        self.assertFalse(self.w.jobs.active, "导出子进程未如期结束")
        self.pump(30)

    def wait_studio_idle(self, timeout: float = 90.0):
        deadline = time.monotonic() + timeout
        while self.w.studio.busy and time.monotonic() < deadline:
            self.pump(30)
        self.assertFalse(self.w.studio.busy, "设计对话工作线程未如期结束")
        self.pump(50)

    def submit_studio(self, *, expect_turn: bool = True):
        studio = self.w.studio
        before = len(studio.chat.turns)
        self.assertTrue(studio.composer.send.isEnabled(), f"发送按钮被禁用：{studio.notice.text()}")
        studio.composer.send.click()
        self.assertTrue(studio.busy, f"提交未启动工作线程：{studio.notice.text()}")
        self.wait_studio_idle()
        if expect_turn:
            self.assertEqual(
                len(studio.chat.turns),
                before + 1,
                f"本轮未记录返回卡片，提示：{studio.notice.text()}",
            )
            return studio.chat.turns[-1]
        return None

    def send_drop(self, paths: list[Path]):
        from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
        from PySide6.QtGui import QDragEnterEvent, QDropEvent

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        enter = QDragEnterEvent(QPoint(12, 12), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.w.dragEnterEvent(enter)
        self.assertTrue(enter.isAccepted(), "拖拽进入事件未被接受")
        drop = QDropEvent(QPointF(12, 12), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        self.w.dropEvent(drop)
        self.pump(30)
        return drop

    def test_startup_navigation_tools_and_responsive_layout(self):
        from desktop_app import Window

        w = self.w
        studio = w.studio
        # 默认打开即进入 AI 对话主入口
        self.assertEqual(w.pages.currentIndex(), Window.STUDIO)
        self.assertTrue(w.nav[0].isChecked())
        self.assertFalse(w.nav[1].isChecked())
        self.assertTrue(studio.shelf.isVisible())
        self.assertFalse(w.export_space.isVisible())
        self.assertEqual(w.network_label.text(), "本机文件")
        self.assertEqual(studio.model.text(), "本机处理")

        # 切换到 DXF 导出主入口
        w.nav[1].click()
        self.pump(30)
        self.assertEqual(w.pages.currentIndex(), 0)
        self.assertTrue(w.nav[1].isChecked())
        self.assertFalse(studio.shelf.isVisible())
        self.assertTrue(w.export_space.isVisible())

        # 通过「更多工具」菜单遍历既有业务页面并核对主入口高亮与对话栏显隐
        expected_nav = {1: 1, 2: 1, 4: 1, 5: 1, 6: 1, 3: 0, 7: 0, 8: 0}
        for page_index, nav_idx in expected_nav.items():
            w.tool_actions[page_index].trigger()
            self.pump(30)
            self.assertEqual(w.pages.currentIndex(), page_index)
            self.assertTrue(w.nav[nav_idx].isChecked())
            self.assertFalse(studio.shelf.isVisible())

        # 返回 AI 对话恢复对话历史栏
        w.nav[0].click()
        self.pump(30)
        self.assertEqual(w.pages.currentIndex(), Window.STUDIO)
        self.assertTrue(studio.shelf.isVisible())

        # 窄/中/宽三种窗口尺寸布局核对
        w.resize(790, 420)
        self.pump(40)
        self.assertEqual(w.sidebar.width(), 169)
        self.assertFalse(studio.history_title.isVisible())
        self.assertFalse(studio.welcome.figure.isVisible())
        self.assertFalse(studio.welcome.actions.isVisible())
        self.assertFalse(studio.welcome.caption.isVisible())
        self.assertFalse(studio.hint.isVisible())
        self.assertEqual(studio.feed.horizontalScrollBar().maximum(), 0)

        w.nav[1].click()
        self.pump(30)
        self.assertFalse(w.active_settings.isVisible())
        self.assertFalse(w.sources.picture.isVisible())

        w.resize(950, 620)
        self.pump(40)
        self.assertEqual(w.sidebar.width(), 169)
        self.assertFalse(w.active_settings.isVisible())
        self.assertTrue(w.sources.picture.isVisible())

        w.nav[0].click()
        self.pump(30)
        self.assertTrue(studio.history_title.isVisible())
        self.assertTrue(studio.welcome.figure.isVisible())
        self.assertTrue(studio.welcome.actions.isVisible())

        w.resize(1260, 840)
        self.pump(40)
        self.assertEqual(w.sidebar.width(), 215)
        self.assertTrue(studio.hint.isVisible())
        w.nav[1].click()
        self.pump(30)
        self.assertTrue(w.active_settings.isVisible())

    def test_dxf_export_real_synthetic_drawing_and_original_isolation(self):
        from openpyxl import load_workbook
        from PySide6.QtWidgets import QMessageBox

        from drawing.files import checksum

        dxf = _write_cutlist_dxf(self.root / "合成书房下料.dxf")
        original_sha = checksum(dxf)

        # 切到 DXF 导出并通过拖拽加入虚构 DXF
        self.w.nav[1].click()
        self.pump(30)
        drop = self.send_drop([dxf])
        self.assertTrue(drop.isAccepted())
        self.assertEqual(self.w.pages.currentIndex(), 0)
        self.assertEqual(self.w.sources.files, [dxf])
        self.assertTrue(self.w.run_button.isEnabled())

        # 非法单价应在启动子进程前被拦截并跳转至设置页
        self.w.settings.prices["平方"].setText("-12")
        with patch.object(QMessageBox, "warning") as warn:
            self.w.run_button.click()
            warn.assert_called_once()
        self.assertEqual(self.w.pages.currentIndex(), 2)
        self.assertFalse(self.w.jobs.active)

        # 修正设置后执行真实子进程出表
        self.w.settings.prices["平方"].setText("128.50")
        self.w.nav[1].click()
        self.pump(20)
        self.w.details.edits["company"].setText("虚构木作坊")
        self.w.details.edits["customer"].setText("测试客户乙")
        self.w.details.edits["project"].setText("书房定制")
        self.w.run_button.click()
        self.assertTrue(self.w.jobs.active)
        # 导出运行期间禁止切回 AI 对话
        self.w.show_page(self.w.STUDIO)
        self.assertEqual(self.w.pages.currentIndex(), 0)
        self.wait_jobs_idle()

        # 验证核查结果页与实际导出的工作簿内容
        self.assertEqual(self.w.pages.currentIndex(), 1)
        self.assertEqual(len(self.w.finished), 1)
        title, outcome = self.w.finished[0]
        self.assertEqual(title, dxf.name)
        self.assertNotIsInstance(outcome, str)
        self.assertEqual(outcome.counts["total"], 3)
        self.assertEqual(outcome.counts["included"], 3)
        self.assertEqual(outcome.counts["pairs"], 1)
        self.assertGreater(outcome.counts["subtotal_cents"], 0)
        self.assertFalse(list(self.output.glob(".cad-work-*")))

        workbook_path = Path(outcome.folder) / outcome.workbook
        self.assertTrue(workbook_path.is_file())
        book = load_workbook(workbook_path)
        self.addCleanup(book.close)
        self.assertIn("报价表（打印版）", book.sheetnames)
        self.assertIn("项目与核查概览", book.sheetnames)
        self.assertIn("二项尺寸核对", book.sheetnames)
        self.assertEqual(book["报价表（打印版）"]["C4"].value, "测试客户乙")
        self.assertEqual(book["报价表（打印版）"]["J4"].value, "虚构木作坊")
        # 原始虚构 DXF 逐字节未变化
        self.assertEqual(checksum(dxf), original_sha)

    def test_studio_three_modes_real_mcp_and_result_dialogs(self):
        from PySide6.QtWidgets import QPushButton

        from drawing.files import checksum
        from drawing.ui.studio_result import EvidenceDialog, Gallery

        studio = self.w.studio
        box = studio.composer

        # 1) 自主绘制模式（简图草图，真实本机 MCP：draw_sketch + complete_drawing + review_drawing + preview_drawing）
        box.prompt.setPlainText("画矩形 920×540")
        sketch = self.submit_studio()
        self.assertEqual(sketch.mode, "draw")
        self.assertIsNone(sketch.result["model"])
        self.assertEqual(sketch.result["phase"], "草图待核对")
        self.assertIn("draw_sketch", sketch.result["events"])
        self.assertIn("complete_drawing", sketch.result["events"])
        self.assertTrue(sketch.file().is_file())
        self.assertGreaterEqual(sketch.result["review"]["dimensions"], 2)

        # 验证图面预览弹窗与核对详情弹窗均可离线打开
        gallery = Gallery(studio, sketch.result)
        self.addCleanup(gallery.close)
        self.assertGreaterEqual(gallery.views.count(), 1)
        evidence = EvidenceDialog(studio, sketch)
        self.addCleanup(evidence.close)
        self.assertGreaterEqual(evidence.tabs.count(), 3)
        self.assertIn("本轮仅使用本机工具", evidence.tabs.widget(evidence.tabs.count() - 2).toPlainText())

        # 2) 审查模式（独立虚构未标矩形 DXF，通过 STUDIO 拖拽加入）
        studio.new.click()
        self.pump(20)
        box.modes["review"].click()
        plain_dir = self.root / "虚构草图"
        plain_dir.mkdir()
        plain_dxf = _write_plain_rect_dxf(plain_dir / "未标矩形.dxf", 1100, 640)
        plain_sha = checksum(plain_dxf)
        drop = self.send_drop([plain_dxf])
        self.assertTrue(drop.isAccepted())
        self.assertEqual(self.w.pages.currentIndex(), self.w.STUDIO)
        self.assertEqual(studio.chat.files.source, plain_dxf.name)
        review_turn = self.submit_studio()
        self.assertEqual(review_turn.mode, "review")
        self.assertEqual(review_turn.result["phase"], "已审查")
        self.assertGreater(review_turn.result["review"]["additions"], 0)
        self.assertEqual(review_turn.result["review"]["errors"], 0)
        # 审查模式只读，不产生任何成果目录，原图不变
        self.assertFalse((plain_dir / "成果").exists())
        self.assertEqual(checksum(plain_dxf), plain_sha)

        # 3) 补全模式（从审查卡片点击「去补标」进入，并另存副本补齐标注）
        complete_btn = next(
            b for b in studio.cards[-1].findChildren(QPushButton) if b.text() == "去补标"
        )
        complete_btn.click()
        self.pump(20)
        self.assertEqual(studio.chat.mode, "complete")
        self.assertFalse(box.preferences.isVisible())
        complete_turn = self.submit_studio()
        self.assertEqual(complete_turn.mode, "complete")
        self.assertEqual(complete_turn.result["phase"], "草图待核对")
        self.assertIn("complete_drawing", complete_turn.result["events"])
        self.assertEqual(complete_turn.result["review"]["additions"], 0)
        self.assertGreaterEqual(complete_turn.result["review"]["dimensions"], 2)
        self.assertTrue(complete_turn.file().is_file())
        self.assertEqual(checksum(plain_dxf), plain_sha)

        # 4) 已完整标注的图纸再次补全时应保持原图不变且不重复生成作业
        studio.new.click()
        self.pump(20)
        box.modes["complete"].click()
        done_copy = plain_dir / "已补标副本.dxf"
        done_copy.write_bytes(complete_turn.file().read_bytes())
        done_sha = checksum(done_copy)
        self.assertTrue(studio.attach([done_copy]))
        idempotent = self.submit_studio()
        self.assertEqual(idempotent.result["phase"], "已审查")
        self.assertIn("未发现可直接补齐", idempotent.result["message"])
        self.assertNotIn("job", idempotent.result)
        self.assertEqual(checksum(done_copy), done_sha)

    def test_studio_millwork_draw_followup_conflict_and_multicomponent_owner(self):
        from PySide6.QtWidgets import QDialog

        from drawing.files import checksum
        from drawing.ui.studio_dialogs import Approval

        proj = self.root / "虚构衣帽间"
        dxf, csv_file = _write_millwork_project(
            proj,
            dxf_name="衣帽间立面.dxf",
            csv_name="衣帽间用料.csv",
            room="衣帽间",
            cabinets=[
                ("C01", 120, 1360, 2320, 580, 1, 2),
                ("C02", 1620, 980, 2320, 580, 1, 2),
            ],
        )
        orig_hashes = (checksum(dxf), checksum(csv_file))
        studio = self.w.studio
        box = studio.composer

        # 1) 尺寸冲突拦截（参考图 C01 宽 1360，口述宽 1600 -> 阻断且不写出试画目录）
        self.assertTrue(studio.attach([dxf, csv_file]))
        box.prompt.setPlainText(
            "柜体 C01 做3扇门，每格2层板，首扇铰链左，宽 1600\n柜体 C02 做2扇门，每格3层板，首扇铰链右"
        )
        conflict = self.submit_studio()
        self.assertEqual(conflict.result["phase"], "待补充")
        self.assertTrue(any("宽" in q or "冲突" in q for q in conflict.result.get("questions", [])))
        self.assertFalse(list((proj / "成果").glob("局部试画_*")) if (proj / "成果").exists() else False)

        # 2) 缺参追问 -> 保留上下文 -> 恢复编辑 -> 补充完整后触发多构件选择 -> 试画校样
        studio.new.click()
        self.pump(20)
        self.assertTrue(studio.attach([dxf, csv_file]))
        box.prompt.setPlainText("柜体 C01 做3扇门\n柜体 C02 做2扇门")
        missing = self.submit_studio()
        self.assertEqual(missing.result["phase"], "待补充")
        self.assertEqual(studio.chat.context, "柜体 C01 做3扇门\n柜体 C02 做2扇门")
        self.assertTrue(box.carry.isVisible())
        self.assertFalse(box.send.isEnabled())

        # 点击「补充上一条要求」应将上下文恢复到输入框并清除携带条
        box.previous.click()
        self.pump(20)
        self.assertEqual(studio.chat.context, "")
        self.assertIn("柜体 C01 做3扇门", box.prompt.toPlainText())
        # 再次发送缺参以继续追问链路
        missing2 = self.submit_studio()
        self.assertEqual(missing2.result["phase"], "待补充")
        self.assertTrue(box.carry.isVisible())

        # 补充剩余参数 -> 全部构件齐全但有 C01/C02 两个构件，要求选择试画构件编号
        box.prompt.setPlainText("柜体 C01 每格2层板，首扇铰链左\n柜体 C02 每格3层板，首扇铰链右")
        choose_owner = self.submit_studio()
        self.assertEqual(choose_owner.result["phase"], "待补充")
        self.assertEqual(studio.chat.owners, ("C01", "C02"))
        self.assertTrue(box.owner.isVisible())
        self.assertFalse(box.send.isEnabled())

        # 下拉选择 C01 后即使输入框为空也可直接提交试画
        box.owner.setCurrentIndex(box.owner.findData("C01"))
        self.pump(20)
        self.assertTrue(box.send.isEnabled())
        sample_turn = self.submit_studio()
        self.assertEqual(sample_turn.result["phase"], "待确认")
        self.assertTrue(sample_turn.can_approve)
        self.assertTrue(sample_turn.file(proof=True).is_file())
        self.assertTrue(sample_turn.file(proof=False).is_file())

        # 3) 校样确认按钮状态联动：修改输入或偏好开关必须令确认按钮失效
        approve_btn = studio.cards[-1].approve
        self.assertIsNotNone(approve_btn)
        self.assertTrue(approve_btn.isEnabled())
        box.prompt.setPlainText("再改一下")
        self.pump(15)
        self.assertFalse(approve_btn.isEnabled())
        self.assertIn("重新试画", approve_btn.toolTip())
        box.prompt.clear()
        self.pump(15)
        self.assertTrue(approve_btn.isEnabled())
        box.preferences.setChecked(False)
        self.pump(15)
        self.assertFalse(approve_btn.isEnabled())
        box.preferences.setChecked(True)
        self.pump(15)
        self.assertTrue(approve_btn.isEnabled())

        # 4) 人工校样对话框门禁校验 + 错误 8 位确认码拒绝且脱敏
        dlg = Approval(studio, sample_turn)
        self.addCleanup(dlg.close)
        self.assertFalse(dlg.submit.isEnabled())
        dlg.checked.setChecked(True)
        dlg.name.setText("复核人甲")
        dlg.code.setText("1234567")
        self.assertFalse(dlg.submit.isEnabled())
        dlg.code.setText("12345678")
        self.assertTrue(dlg.submit.isEnabled())
        dlg.close()

        wrong_code = "11111111"

        def submit_wrong_code(dialog):
            dialog.checked.setChecked(True)
            dialog.name.setText("复核人甲")
            dialog.code.setText(wrong_code)
            return QDialog.Accepted

        with patch.object(Approval, "exec", submit_wrong_code):
            approve_btn.click()
            self.assertTrue(studio.busy)
            self.wait_studio_idle()
        self.assertFalse(sample_turn.approved)
        self.assertTrue(sample_turn.can_approve)
        self.assertTrue(studio.notice.isVisible())
        self.assertNotIn(wrong_code, studio.notice.text())
        self.assertEqual((checksum(dxf), checksum(csv_file)), orig_hashes)

    def test_studio_knowledge_lifecycle_and_preference_vs_standard_effect(self):
        import ezdxf
        from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox

        from drawing.files import checksum
        from drawing.ui.studio_knowledge import Library, RuleEditor, Suggestions

        proj = self.root / "虚构书房"
        dxf, csv_file = _write_millwork_project(
            proj,
            dxf_name="书房立面.dxf",
            csv_name="书房用料.csv",
            room="书房",
            cabinets=[("C01", 100, 1200, 2300, 560, 1, 2)],
            thickness=18,
        )
        studio = self.w.studio
        box = studio.composer
        self.assertTrue(studio.attach([dxf, csv_file]))

        # 打开项目知识库：提议偏好「每格层板数=3」-> 初始待审核，不生效
        lib = Library(studio, proj)
        self.addCleanup(lib.close)
        editor = RuleEditor(lib)
        editor.kind.setCurrentText("偏好")
        editor.section.setCurrentIndex(editor.section.findData("cabinets"))
        editor.key.setCurrentIndex(editor.key.findData("shelves"))
        editor.value.setText("3")
        editor.source.setText("虚构书房样板")
        editor.reason.setText("常规三层隔板")
        editor.propose()
        editor.deleteLater()
        self.assertEqual(len(lib.book.history), 1)
        self.assertEqual(len(lib.book.active), 0)
        self.assertEqual(lib.book.history[0].status, "待审核")

        # 人工审核采用
        with patch.object(QInputDialog, "getText", return_value=("审核员甲", True)):
            lib.adopt.click()
        self.assertEqual(len(lib.book.active), 1)
        self.assertEqual(lib.book.active[0].status, "已采用")

        # 启用设计偏好：不写层板数即可自动采用知识库「3」并进入试画待确认
        box.preferences.setChecked(True)
        box.prompt.setPlainText("做2扇门，首扇铰链左")
        with_pref = self.submit_studio()
        self.assertEqual(with_pref.result["phase"], "待确认")
        self.assertEqual(with_pref.result["design"]["applied_count"], 1)

        # 关闭设计偏好：同样提示词应要求补充层板数
        studio.new.click()
        self.pump(20)
        self.assertTrue(studio.attach([dxf, csv_file]))
        box.preferences.setChecked(False)
        box.prompt.setPlainText("做2扇门，首扇铰链左")
        without_pref = self.submit_studio()
        self.assertEqual(without_pref.result["phase"], "待补充")

        # 新增并采用强制「规范」（板厚=25，而用料表为 18）：即使关闭偏好也必须拦截
        lib.reload()
        std_editor = RuleEditor(lib)
        std_editor.kind.setCurrentText("规范")
        std_editor.section.setCurrentIndex(std_editor.section.findData("cabinets"))
        std_editor.key.setCurrentIndex(std_editor.key.findData("thickness"))
        std_editor.value.setText("25")
        std_editor.source.setText("虚构工艺规范")
        std_editor.reason.setText("高柜板厚下限")
        std_editor.propose()
        std_editor.deleteLater()
        with patch.object(QInputDialog, "getText", return_value=("审核员甲", True)):
            lib.adopt.click()
        self.assertEqual(len(lib.book.active), 2)

        studio.new.click()
        self.pump(20)
        self.assertTrue(studio.attach([dxf, csv_file]))
        box.preferences.setChecked(False)
        box.prompt.setPlainText("做2扇门，每格3层板，首扇铰链左")
        blocked_by_std = self.submit_studio()
        self.assertEqual(blocked_by_std.result["phase"], "待补充")
        self.assertTrue(
            any("规范" in q or "25" in q or "板厚" in q for q in blocked_by_std.result.get("questions", []))
        )

        # 修订（替换）与撤回流程
        lib.reload()
        # 选中刚采用的规范行并修订为 18 -> 采用后旧版变为「已替换」
        revise_editor = RuleEditor(lib, lib.selected())
        revise_editor.value.setText("18")
        revise_editor.reason.setText("调整为常规板厚")
        revise_editor.propose()
        revise_editor.deleteLater()
        with patch.object(QInputDialog, "getText", return_value=("审核员乙", True)):
            lib.adopt.click()
        statuses = [r.status for r in lib.book.history]
        self.assertIn("已替换", statuses)
        # 撤回当前已采用项
        with patch.object(QInputDialog, "getText", return_value=("审核员乙", True)):
            lib.revoke.click()
        self.assertIn("已撤回", [r.status for r in lib.book.history])

        # 从虚构历史 DXF 提取图层配色 -> 仅进入「待审核」且原历史图不变
        hist_dxf = _write_plain_rect_dxf(self.root / "历史参考图层.dxf", 900, 500)
        layers_doc = ezdxf.readfile(hist_dxf)
        layers_doc.layers.add("AX-DIM", color=3)
        layers_doc.saveas(hist_dxf)
        hist_sha = checksum(hist_dxf)
        active_before = len(lib.book.active)
        with (
            patch.object(QFileDialog, "getOpenFileName", return_value=(str(hist_dxf), "")),
            patch.object(QInputDialog, "getText", return_value=("历史样例配色", True)),
            patch.object(Suggestions, "exec", return_value=QDialog.Accepted),
        ):
            lib.import_rules("layers")
            count = len(lib.book.history)
            with patch.object(QMessageBox, "information") as info:
                lib.import_rules("layers")
                info.assert_called_once()
            self.assertEqual(len(lib.book.history), count)
        self.assertEqual(len(lib.book.active), active_before)
        self.assertTrue(
            any(
                r.status == "待审核" and r.section == "layers" and r.field == "AX-DIM" and r.value == 3
                for r in lib.book.history
            )
        )
        self.assertEqual(checksum(hist_dxf), hist_sha)

    def test_studio_cancel_stop_busy_locking_and_exception_redaction(self):
        from PySide6.QtGui import QCloseEvent

        import drawing.ui.studio as studio_mod

        studio = self.w.studio
        box = studio.composer

        # 1) 运行中锁定界面 + 触发关闭保护/停止本轮 + 恢复可用
        started = threading.Event()

        def slow_design(work, request, *, config, consent, progress, cancelled):
            progress("正在执行虚构试画")
            started.set()
            deadline = time.monotonic() + 10
            while not cancelled() and time.monotonic() < deadline:
                time.sleep(0.02)
            raise ValueError("本轮已停止。已生成的独立副本仍保留。")

        box.prompt.setPlainText("画矩形 500×400")
        with patch.object(studio_mod, "run_design", side_effect=slow_design):
            box.send.click()
            self.assertTrue(started.wait(timeout=5), "工作线程未进入处理函数")
            self.pump(30)
            self.assertTrue(studio.busy)
            self.assertFalse(self.w.nav[1].isEnabled())
            self.assertFalse(self.w.tools.isEnabled())
            self.assertFalse(studio.header.isEnabled())
            self.assertFalse(studio.shelf.isEnabled())
            self.assertEqual(box.send.accessibleName(), "停止本轮")
            # 运行期间切换主页面必须被阻止
            self.w.show_page(0)
            self.assertEqual(self.w.pages.currentIndex(), self.w.STUDIO)
            # 尝试关闭窗口：应忽略关闭事件并转为请求停止
            close_ev = QCloseEvent()
            self.w.closeEvent(close_ev)
            self.assertFalse(close_ev.isAccepted())
            self.assertTrue(studio.worker.isInterruptionRequested())
            self.assertIn("正在停止", studio.notice.text())
            self.wait_studio_idle()

        self.assertTrue(self.w.nav[1].isEnabled())
        self.assertTrue(self.w.tools.isEnabled())
        self.assertTrue(studio.header.isEnabled())
        self.assertIn("本轮已停止", studio.notice.text())
        self.assertEqual(len(studio.chat.turns), 0)

        # 2) 整套出图复测期间 close_requested 应拒绝关闭且不中断审批任务
        release_approve = threading.Event()
        approve_started = threading.Event()

        def slow_approve(progress, cancelled):
            approve_started.set()
            release_approve.wait(timeout=5)
            return {"phase": "整套已复测", "message": "ok", "events": ["approve_and_draw"]}

        proof_turn = studio_mod.Turn(studio.chat.files, "draw", "试画", "试画")
        studio.approving = proof_turn
        studio.pending = studio_mod.Turn(studio.chat.files, "approve", "校样确认", "确认")
        studio.start(slow_approve, "正在复测")
        self.assertTrue(approve_started.wait(timeout=5))
        self.assertFalse(studio.close_requested())
        self.assertFalse(studio.worker.isInterruptionRequested())
        self.assertIn("请结束后再关闭窗口", studio.notice.text())
        release_approve.set()
        self.wait_studio_idle()
        self.assertTrue(proof_turn.approved)

        # 3) Task.run() 异常分类与路径脱敏（ValueError / TimeoutError / RuntimeError）
        raw_root = studio._home()
        for exc, expected_sub, forbidden in (
            (ValueError(f"解析失败：{raw_root}\\内部文件.dxf"), "项目目录", str(raw_root)),
            (TimeoutError("backend timeout"), "文件或服务暂时不可用", "backend timeout"),
            (RuntimeError("internal crash detail"), "本次处理意外中断", "internal crash detail"),
        ):
            studio.new.click()
            self.pump(20)
            box.prompt.setPlainText("画矩形 300×200")
            with patch.object(studio_mod, "run_design", side_effect=exc):
                box.send.click()
                self.wait_studio_idle()
            self.assertTrue(studio.notice.isVisible())
            self.assertIn(expected_sub, studio.notice.text())
            self.assertNotIn(forbidden, studio.notice.text())

    def test_studio_validation_model_consent_local_loopback_and_outage(self):
        from PySide6.QtWidgets import QDialog, QMessageBox

        from drawing.ai_transport import Config
        from drawing.ui.studio_dialogs import Consent, ModelSettings
        from drawing.ui.studio_result import EvidenceDialog

        studio = self.w.studio
        box = studio.composer

        # 1) 输入与模式边界校验
        studio.submit()
        self.assertIn("先写下你的要求", studio.notice.text())

        bad_txt = self.root / "非图纸.txt"
        bad_txt.write_text("hello", encoding="utf-8")
        self.assertFalse(studio.attach([bad_txt]))
        self.assertIn("CAD 图", studio.notice.text())

        dxf1 = _write_plain_rect_dxf(self.root / "图一.dxf")
        dxf2 = _write_plain_rect_dxf(self.root / "图二.dxf")
        self.assertFalse(studio.attach([dxf1, dxf2]))
        self.assertIn("多张参考图请分开处理", studio.notice.text())

        only_csv = self.root / "仅有清单.csv"
        only_csv.write_text("构件编号,材质,板厚(mm),背板厚,原板长,原板宽\nC01,浅橡木,18,9,2800,1220\n", encoding="utf-8")
        self.assertTrue(studio.attach([only_csv]))
        box.prompt.setPlainText("做2扇门")
        studio.submit()
        self.assertIn("请同时选择参考图", studio.notice.text())
        self.assertFalse(studio.busy)

        # 补全模式禁止附带材料清单
        box.modes["complete"].click()
        self.assertTrue(studio.attach([dxf1, only_csv]))
        studio.submit()
        self.assertIn("补全只处理已有的 DXF 草图", studio.notice.text())
        self.assertFalse(studio.busy)

        # DWG 附件必须经过本机明确确认，默认选 No 不启动任务
        studio.new.click()
        self.pump(20)
        fake_dwg = self.root / "虚构图.dwg"
        fake_dwg.write_bytes(b"AC1032-placeholder")
        self.assertTrue(studio.attach([fake_dwg]))
        box.modes["review"].click()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask_dwg:
            studio.submit()
            ask_dwg.assert_called_once()
            self.assertEqual(ask_dwg.call_args.args[-1], QMessageBox.No)
        self.assertFalse(studio.busy)

        # 2) 模型设置凭据隔离（未填密钥拦截、非 HTTPS 远程拦截、换地址清空密钥、关闭清空输入框）
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "", "CAD_EXPORT_AI_KEY": ""}, clear=False):
            ms = ModelSettings(studio, None)
            self.addCleanup(ms.close)
            ms.kind.setCurrentIndex(1)
            ms.save()
            self.assertFalse(ms.error.isHidden())
            self.assertIn("密钥", ms.error.text())
            ms.kind.setCurrentIndex(2)
            ms.host.setText("http://remote.example.invalid/v1")
            ms.model.setText("demo-model")
            ms.secret.setText("secret-token-xyz")
            ms.save()
            self.assertFalse(ms.error.isHidden())
            self.assertIn("HTTPS", ms.error.text())
            ms.host.setText("https://remote.example.invalid/v1")
            self.assertEqual(ms.secret.text(), "")
            ms.secret.setText("temp-secret")
            ms.reject()
            self.assertEqual(ms.secret.text(), "")

        # 3) 资料授权弹窗 + 本机回环 127.0.0.1 协议实测 + 503 服务停机恢复
        stub = _LoopbackModelServer()
        self.addCleanup(stub.close)
        secret_value = "local-ephemeral-key-999"
        studio.new.click()
        self.pump(20)
        studio.config = Config(stub.base_url, "local-stub-v1", secret_value, timeout=15)
        studio.update_title()
        self.assertEqual(studio.model.text(), "兼容模型")
        box.prompt.setPlainText("请帮我设计一个虚构展示架")

        # 拒绝资料授权：0 请求发送、不产生对话轮次
        with patch.object(Consent, "exec", return_value=QDialog.Rejected):
            studio.submit()
        self.assertFalse(studio.busy)
        self.assertEqual(len(stub.requests), 0)
        self.assertEqual(len(studio.chat.turns), 0)

        # 同意资料授权（默认不发图片）：走真实 Studio -> Consent -> Task -> run_design -> Model -> 127.0.0.1
        seen_default_images = []

        def accept_consent(dialog):
            seen_default_images.append(dialog.images.isChecked())
            return QDialog.Accepted

        with patch.object(Consent, "exec", accept_consent):
            turn = self.submit_studio()
        self.assertEqual(seen_default_images, [False])
        self.assertEqual(len(stub.requests), 1)
        self.assertEqual(turn.result["phase"], "待补充")
        self.assertIn("台面离地高度", turn.result["message"])
        self.assertEqual(turn.result["model"]["calls"], 1)
        self.assertEqual(turn.result["model"]["input_tokens"], 42)
        self.assertEqual(turn.result["model"]["output_tokens"], 18)
        self.assertNotIn(secret_value, json.dumps(turn.result, ensure_ascii=False))
        ev = EvidenceDialog(studio, turn)
        self.addCleanup(ev.close)
        log_text = ev.tabs.widget(ev.tabs.count() - 2).toPlainText()
        self.assertIn("42", log_text)
        self.assertNotIn(secret_value, log_text)

        # 模拟模型服务 503 停机故障：应安全恢复、解锁按钮且不泄露密钥
        stub.status_code = 503
        studio.new.click()
        self.pump(20)
        box.prompt.setPlainText("画一个带斜撑的虚构架子")
        with patch.object(Consent, "exec", return_value=QDialog.Accepted):
            box.send.click()
            self.wait_studio_idle()
        self.assertTrue(studio.notice.isVisible())
        self.assertNotIn(secret_value, studio.notice.text())
        self.assertTrue(box.send.isEnabled())

        # 预检可通过，但关闭请求也可能被其他子页拒绝。仅在窗口实际关闭时清除模型配置。
        self.assertTrue(studio.close_requested())
        self.assertIsNotNone(studio.config)
        self.assertTrue(self.w.close())
        self.assertIsNone(studio.config)

    def test_original_drawing_isolation_and_history_switching(self):
        from PySide6.QtWidgets import QMessageBox

        from drawing.files import checksum
        from drawing.ui.studio_files import Attachments

        external = self.root / "外部原图目录"
        project = self.root / "隔离项目目录"
        project.mkdir()
        ext_dxf, ext_csv = _write_millwork_project(
            external,
            dxf_name="原始立面.dxf",
            csv_name="原始用料.csv",
            room="门厅",
            cabinets=[("C01", 100, 1120, 2280, 560, 1, 2)],
        )
        # 项目目录预先存在同名文件，验证导入不会覆盖已有文件
        preexisting = project / "原始立面.dxf"
        preexisting_bytes = b"PREEXISTING-PROTECTED-CONTENT"
        preexisting.write_bytes(preexisting_bytes)
        ext_dxf_sha = checksum(ext_dxf)
        ext_csv_sha = checksum(ext_csv)
        preexisting_sha = checksum(preexisting)

        studio = self.w.studio
        box = studio.composer
        studio.chat.change_files(Attachments(project))
        studio.refresh()

        # 1) 拒绝复制到项目目录：不创建副本、附件状态不变
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            self.assertFalse(studio.attach([ext_dxf, ext_csv]))
        self.assertEqual(studio.chat.files.source, "")
        self.assertEqual(studio.chat.files.materials, "")
        self.assertEqual(sorted(p.name for p in project.iterdir()), ["原始立面.dxf"])

        # 2) 确认复制到项目目录：自动另存为新文件名，保护原目录与同名旧文件
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(studio.attach([ext_dxf, ext_csv]))
        self.assertEqual(studio.chat.files.root, project.resolve())
        self.assertEqual(studio.chat.files.source, "原始立面_2.dxf")
        self.assertEqual(studio.chat.files.materials, "原始用料.csv")
        copied_dxf = project / studio.chat.files.source
        copied_csv = project / studio.chat.files.materials
        self.assertEqual(checksum(copied_dxf), ext_dxf_sha)
        self.assertEqual(checksum(preexisting), preexisting_sha)

        # 在项目副本上依次执行审查与试画，核实外部原图、同名旧文件与项目副本均零改动
        box.modes["review"].click()
        box.prompt.setPlainText("做2扇门，每格3层板，首扇铰链左")
        reviewed = self.submit_studio()
        self.assertEqual(reviewed.result["phase"], "已审查")

        box.modes["draw"].click()
        box.prompt.setPlainText("做2扇门，每格3层板，首扇铰链左")
        drawn = self.submit_studio()
        self.assertEqual(drawn.result["phase"], "待确认")
        self.assertEqual(checksum(ext_dxf), ext_dxf_sha)
        self.assertEqual(checksum(ext_csv), ext_csv_sha)
        self.assertEqual(checksum(preexisting), preexisting_sha)
        self.assertEqual(checksum(copied_dxf), ext_dxf_sha)
        self.assertEqual(checksum(copied_csv), ext_csv_sha)
        self.assertEqual(preexisting.read_bytes(), preexisting_bytes)

        # 3) 多对话历史隔离与切换
        first_chat = studio.chat
        studio.new.click()
        self.pump(20)
        box.modes["complete"].click()
        box.prompt.setPlainText("第二段对话草稿")
        studio.refresh_history()
        self.assertEqual(studio.history.count(), 2)
        second_chat = studio.chat
        self.assertIsNot(first_chat, second_chat)
        # 切换回首段对话并验证轮次、模式与附件完整恢复
        first_row = studio.listed.index(first_chat)
        studio.history.setCurrentRow(first_row)
        self.pump(30)
        self.assertIs(studio.chat, first_chat)
        self.assertEqual(len(studio.chat.turns), 2)
        self.assertEqual(studio.chat.mode, "draw")
        self.assertEqual(studio.chat.files.source, "原始立面_2.dxf")


if __name__ == "__main__":
    unittest.main()
