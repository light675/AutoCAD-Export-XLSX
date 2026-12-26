# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扫描进度的保存、原文定位、图像完整性与另存回归。"""

from __future__ import annotations

import json
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from openpyxl import load_workbook
from PIL import Image

from desktop_models import Project
from drawing.scans.assets import CHECKSUMS, model_dir
from drawing.scans.drafts import load_session, save_session
from drawing.scans.pipeline import analyze_scan, append_page, save_review
from drawing.scans.regions import Selection, adopt, matching_header, position, recognize_selection
from drawing.scans.review import Review
from drawing.scans.types import ScanPage, Word
from export_factory_csv import ExportTables


def words(values, y):
    return [Word(v, 0.95, 20 + 110 * i, y, 102 + 110 * i, y + 25) for i, v in enumerate(values)]


class Progress(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        tables = ExportTables()
        data = words(["编号", "板件名称", "长", "宽", "厚", "数量"], 20) + words(
            ["A01", "侧板", "1800", "420", "18", "1"], 78
        )
        append_page(tables, ScanPage(1, 690, 220, data))
        append_page(tables, ScanPage(2, 690, 220, []))
        save_review(tables, self.root, "图纸.pdf")
        self.meta = self.root / "扫描复核" / "review.json"
        self.session = load_session(self.meta)
        self.review = self.session.review
        for n in self.review.pages:
            Image.new("RGB", (690, 220), "white").save(self.review.image(n))
        self.row = self.session.rows[0]
        self.box = Selection(
            1,
            (8, 70, 679, 108),
            "A01 左侧板 1800 420 18 1",
            0.92,
            [{**self.row, "部件名称": "左侧板"}],
            header="P001-0001",
        )

    def test_headers_and_identity(self):
        self.assertEqual(matching_header(self.review, 1, self.box.rect)[0], "P001-0001")
        self.assertFalse(matching_header(self.review, 1, (16, 70, 100, 115))[1])
        self.assertFalse(matching_header(self.review, 2, self.box.rect)[1])
        self.assertEqual(self.row["处理"], "待核")
        self.assertEqual(self.session.source, "图纸.pdf")

    def test_replacement_never_keeps_old_payment_authorization(self):
        self.row["处理"] = "计入"
        first = self.row["图框ID"]
        anchor = adopt(self.review, self.session.rows, self.box, replace=self.row)
        self.assertNotEqual(first, anchor)
        self.assertIn(first, self.review.lines)
        self.assertEqual(len(self.session.rows), 1)
        self.assertEqual(self.session.rows[0]["处理"], "待核")
        self.assertEqual(self.session.rows[0]["部件名称"], "左侧板")
        self.assertEqual(self.review.lines[anchor]["关联标注"], "P001-0001")
        self.assertEqual(self.review.items[0]["部件名称"], "侧板")
        state = load_session(save_session(self.session))
        self.assertEqual(state.review.lines[anchor], self.review.lines[anchor])
        self.assertEqual(state.rows[0]["图框ID"], anchor)

    def test_cannot_replace_another_page_or_another_line(self):
        for page, rect in [
            (2, self.box.rect),
            (1, (35, 140, 510, 190)),
            (3, self.box.rect),
            (1, (30, 0, 920, 50)),
        ]:
            selection = Selection(page, rect, "", None, [self.row])
            with self.assertRaises(ValueError):
                adopt(self.review, self.session.rows, selection, replace=self.row)
        self.assertEqual(len(self.review.lines), 2)
        self.assertEqual(self.session.rows, [self.row])

    def test_add_on_page_without_text_preserves_evidence(self):
        manual = Selection(2, (85, 81, 660, 120), "", None, [])
        with self.assertRaises(ValueError):
            adopt(self.review, self.session.rows, manual)
        anchor = adopt(self.review, self.session.rows, manual, manual=True)
        self.assertEqual(anchor, "P002-0001")
        self.assertEqual(self.session.rows[-1]["处理"], "待核")
        self.session.page = 2
        saved = load_session(save_session(self.session))
        self.assertEqual(saved.page, 2)
        self.assertEqual(saved.review.lines[anchor]["类型"], "手工框选")
        self.assertEqual(len(saved.rows), 2)
        book = saved.review.export(self.root / "out.xlsx", saved.rows, Project(), saved.source)
        workbook = load_workbook(book, read_only=True)
        self.addCleanup(workbook.close)
        self.assertIn("扫描原文", workbook.sheetnames)
        self.assertTrue(any("手工补录" in row for row in workbook["扫描原文"].values))

    def test_repeated_save_preserves_manual_data_and_does_not_store_header(self):
        self.row.update({"部件名称": "人工核定侧板", "处理": "计入", "客户名称": "不应保留", "单价": 498.5})
        initial = self.meta.read_bytes()
        first = save_session(self.session)
        last = save_session(self.session)
        self.assertNotEqual(first, last)
        self.assertEqual(self.meta.read_bytes(), initial)
        text = first.read_text(encoding="utf8")
        self.assertNotIn("不应保留", text)
        self.assertNotIn("498.5", text)
        self.assertNotIn(str(self.root), text)
        state = load_session(first)
        self.assertEqual(state.rows[0]["处理"], "计入")
        self.assertEqual(state.rows[0]["部件名称"], "人工核定侧板")
        self.assertEqual(load_session(self.meta).rows[0]["处理"], "待核")

    def test_mixed_previews_and_edited_json_are_rejected(self):
        draft = save_session(self.session)
        self.review.image(2).write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "不一致"):
            load_session(draft)
        self.meta.write_bytes(self.meta.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "已改变"):
            save_session(self.session)

    def test_invalid_draft_and_multiple_locators(self):
        path = save_session(self.session)
        data = json.loads(path.read_bytes())
        data["extra"] = [next(iter(self.review.lines.values()))]
        path.write_text(json.dumps(data), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "重复定位"):
            load_session(path)
        path.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "损坏"):
            load_session(path)
        self.row.update({"处理": "计入", "数量": "?"})
        with self.assertRaisesRegex(ValueError, "数量"):
            save_session(self.session)

    def test_reject_orphan_page_and_invalid_score(self):
        base = json.loads(self.meta.read_bytes())
        for key, value in [
            ("置信度", "high"),
            ("置信度", float("nan")),
            ("左", -1),
            ("页码", 2),
            ("定位号", "../other"),
        ]:
            with self.subTest(key=key):
                item = {**base["lines"][0], key: value}
                self.meta.write_text(
                    json.dumps({**base, "lines": [item, *base["lines"][1:]]}), encoding="utf8"
                )
                with self.assertRaises(ValueError):
                    Review.open(self.root)

    @unittest.skipUnless(
        all(find_spec(name) for name in ("onnxruntime", "cv2"))
        and all((model_dir() / name).is_file() for name in CHECKSUMS),
        "需要安装离线识别依赖及模型",
    )
    def test_reread_image_region_on_real_engine(self):
        from drawing.scans.demo import sample_scan
        from drawing.scans.inference import OfflineOCR

        try:
            sample = sample_scan()
        except ValueError:
            self.skipTest("需要可用的中文字体")
        stage = self.root / "crop"
        stage.mkdir()
        path = stage / "scan.png"
        sample.save(path)
        engine = OfflineOCR()
        analyze_scan(path, stage=stage, engine=engine)
        review = Review.open(stage)
        entry = review.lines[review.items[2]["图框ID"]]
        x, y, x2, y2 = position(entry)
        box = (x - 9, y - 5, x2 + 9, y2 + 5)
        result = recognize_selection(
            review.image(1), 1, sample.size, box, matching_header(review, 1, box), engine=engine
        )
        self.assertEqual(result.records[0]["部件名称"], "活动层板")
        self.assertEqual(result.records[0]["数量"], "3")
        self.assertEqual(result.header, "P001-0002")
        with self.assertRaisesRegex(ValueError, "太小"):
            recognize_selection(review.image(1), 1, sample.size, (30, 30, 32, 32), engine=engine)
