# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""定位、页码、低分隔离、旋转识别与复核回写。样例均由测试现场生成。"""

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
from drawing.scans.pages import images, scale_limit
from drawing.scans.pipeline import analyze_scan, append_page, read_page
from drawing.scans.review import Review
from drawing.scans.rows import readings
from drawing.scans.types import ScanPage, ScanSettings, Word
from export_factory_csv import ExportTables
from quote_data import prepare_lines

HAS_MODELS = all((model_dir() / name).is_file() for name in CHECKSUMS)
HAS_RUNTIME = all(find_spec(x) for x in ("onnxruntime", "cv2", "numpy"))


def words(row, y, score=0.99):
    return [Word(s, score, 120 * i, y, 120 * i + 76, y + 30) for i, s in enumerate(row) if s]


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.header = words(("编号", "板件名称", "长(cm)", "宽", "厚度", "数量"), 20)
        self.row = words(("G01", "左侧板", "180", "400", "18", "2"), 100)

    def test_spatial_columns_keep_gaps(self):
        for i, key in ((1, "部件名称"), (2, "长(mm)"), (3, "宽(mm)"), (4, "厚(mm)"), (5, "数量")):
            with self.subTest(missing=key):
                data = readings(self.header[::-1] + [w for n, w in enumerate(self.row) if n != i])[-1]
                self.assertEqual(data.rows[0].get(key, ""), "")
                self.assertIn(key, data.warning)
                if i != 5:
                    self.assertEqual(data.rows[0]["数量"], "2")
                if i != 2:
                    self.assertEqual(data.rows[0]["长(mm)"], "1800")

    def test_no_pricing_from_scan_even_if_confident(self):
        tables = ExportTables()
        append_page(tables, ScanPage(4, 900, 450, [*self.header, *self.row]))
        self.assertEqual(prepare_lines(tables.latest)[0].action, "待核")
        self.assertEqual(tables.latest[0]["图框ID"], "P004-0002")
        self.assertEqual(tables.ocr_lines[1]["左"], 0)
        self.assertEqual(tables.ocr_pages[0]["明细"], 1)

    def test_free_annotations_missing_qty_and_pair(self):
        tables = ExportTables()
        scan = [
            Word("G01 侧板 1800×400×18", 0.72, 30, 30, 230, 56),
            Word("挡板 400×360", 0.99, 30, 95, 220, 121),
        ]
        append_page(tables, ScanPage(1, 800, 900, scan))
        self.assertEqual(tables.latest[0]["数量"], "")
        self.assertEqual(tables.pairs[0]["尺寸二(mm)"], 360)
        self.assertIn("低置信度", tables.ocr_lines[0]["核查提示"])
        self.assertEqual(tables.ocr_pages[0]["低分行"], 1)
        self.assertEqual(len(tables.latest), 1)

    def test_not_merging_far_apart_dimensions(self):
        scan = [Word("侧板 1200", 0.9, 30, 30, 120, 56), Word("×400×18", 0.95, 600, 30, 700, 56)]
        self.assertFalse(any(r.rows for r in readings(scan)))

    def test_header_spec_and_poisoned_unit_price(self):
        header = words(["编号", "产品名称", "规格", "数量", "单价", "客户姓名"], 0)
        row = words(["A01", "层板", "300x400x18", "3", "125", "甲"], 52)
        record = readings(header + row)[1].rows[0]
        self.assertNotIn("单价", record)
        self.assertNotIn("客户姓名", record)
        self.assertEqual(record["长(mm)"], "300")

    def test_unreadable_page_reports_no_match(self):
        tables = ExportTables()
        append_page(tables, ScanPage(3, 180, 180, []))
        self.assertIn("未检测到文字", tables.issues[0]["详细说明"])
        self.assertFalse(tables.latest)


class PageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_page_guard(self):
        self.assertEqual(list(ScanSettings(first=5, last=6).pages(20)), [5, 6])
        self.assertLess(scale_limit(26000, 8000), 0.3)
        for settings in (
            ScanSettings(first=0),
            ScanSettings(dpi=900),
            ScanSettings(rotation="-90"),
            ScanSettings(first=5, last=2),
            ScanSettings(threshold=float("nan")),
        ):
            with self.assertRaises(ValueError):
                settings.validate()
        with self.assertRaises(ValueError):
            ScanSettings().pages(101)
        with self.assertRaises(ValueError):
            ScanSettings(last=4).pages(3)

    def test_tiff_range_and_transparency(self):
        path = self.root / "输入.tiff"
        first = Image.new("RGB", (110, 80), "black")
        second = Image.new("RGBA", (60, 90), (20, 0, 0, 0))
        first.save(path, save_all=True, append_images=[second])
        (page,) = list(images(path, ScanSettings(first=2)))
        self.assertEqual(page[:2], (2, 2))
        self.assertEqual(page[2].getpixel((1, 1)), (255, 255, 255))

    def test_bad_image(self):
        path = self.root / "坏图.png"
        path.write_text("not png")
        with self.assertRaisesRegex(ValueError, "图片"):
            list(images(path, ScanSettings()))

    @unittest.skipUnless(find_spec("pypdfium2"), "PDF 测试需要 pypdfium2")
    def test_pdf_range_and_bad_pdf(self):
        path = self.root / "两页.pdf"
        page = Image.new("RGB", (200, 160), "white")
        page.save(path, save_all=True, append_images=[page], resolution=72)
        n, total, img = next(images(path, ScanSettings(first=2, dpi=72)))
        self.assertEqual((n, total, img.size), (2, 2, (200, 160)))
        path.write_bytes(b"%PDF-1.2 broken")
        with self.assertRaisesRegex(ValueError, "PDF"):
            list(images(path, ScanSettings()))

    def test_review_requires_explicit_decision_preserves_old_file(self):
        tables = ExportTables()
        append_page(tables, ScanPage(2, 720, 720, [Word("G01 侧板 1800×400×18=2", 0.72, 32, 42, 620, 85)]))
        directory = self.root / "扫描复核"
        directory.mkdir()
        meta = {"version": 1, "items": tables.latest, "pages": tables.ocr_pages, "lines": tables.ocr_lines}
        (directory / "review.json").write_text(json.dumps(meta), encoding="utf-8")
        session = Review.open(self.root)
        target = self.root / "原报价.xlsx"
        target.write_bytes(b"original")
        with self.assertRaisesRegex(ValueError, "数量"):
            session.export(target, [{**session.items[0], "处理": "计入", "数量": "?"}], Project(), "a.pdf")
        changed = {**session.items[0], "处理": "计入", "部件名称": "左侧板"}
        new_path = session.export(target, [changed], Project(), "a.pdf")
        self.assertEqual(target.read_bytes(), b"original")
        self.assertNotEqual(target, new_path)
        wb = load_workbook(new_path)
        self.addCleanup(wb.close)
        self.assertEqual(wb.active["C10"].value, "左侧板")
        self.assertEqual(wb.active["M10"].value, "计入")
        self.assertIn("扫描原文", wb.sheetnames)


@unittest.skipUnless(HAS_RUNTIME, "安装 requirements-scan.txt 后可运行")
class ImagingTests(unittest.TestCase):
    def test_decode_and_seam(self):
        import numpy as np

        from drawing.scans.imaging import Region, join_edges, suppress
        from drawing.scans.inference import _decode

        logits = np.eye(3)[[0, 1, 1, 0, 1, 2, 2, 0]]
        self.assertEqual(_decode(logits, ["", "0", "A"]), ("00A", 1.0))
        left = Region(450, 10, 900, 60, 0.91, True)
        right = Region(720, 11, 1130, 62, 0.91, True)
        whole = join_edges([right, left])
        self.assertEqual([b.box for b in whole], [(450, 10, 1130, 62)])
        self.assertEqual(left.rotate(90, 1000, 500).box, (440, 450, 490, 900))
        self.assertEqual(len(suppress(whole + whole)), 1)


@unittest.skipUnless(HAS_MODELS and HAS_RUNTIME, "完整识别测试需安装扫描依赖并准备模型")
class RealRecognition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from drawing.scans.demo import sample_scan
        from drawing.scans.inference import OfflineOCR

        try:
            cls.sample = sample_scan()
        except ValueError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        cls.engine = OfflineOCR()

    def test_bidirectional_notes_are_not_reversed(self):
        from PIL import ImageDraw

        from drawing.scans.demo import chinese_font

        page = Image.new("RGB", (1440, 1000), "white")
        font = chinese_font(36)
        for i, rotation in enumerate((90, 270, 0, 180)):
            label = Image.new("RGB", (600, 84), "white")
            ImageDraw.Draw(label).text(
                (300, 42), f"G0{i + 1}  侧板  {1730 + i}×420×18={i + 1}", font=font, anchor="mm", fill="black"
            )
            page.paste(
                label.rotate(rotation, expand=True), ((150, 410, 720, 720)[i], (170, 170, 210, 510)[i])
            )
        page = read_page(page, 1, ScanSettings(), self.engine)
        rows = [r for line in readings(page.words) for r in line.rows]
        self.assertEqual(
            sorted((str(r["长(mm)"]), str(r["数量"])) for r in rows),
            [(str(1730 + i), str(i + 1)) for i in range(4)],
        )

    def test_recognition_rotation_and_tilt(self):
        for rotation in (0, 90, 180, 270, 3):
            with self.subTest(angle=rotation):
                img = self.sample.rotate(
                    rotation, expand=True, fillcolor="white", resample=Image.Resampling.BILINEAR
                )
                page = read_page(img, 1, ScanSettings(), self.engine)
                rows = [row for entry in readings(page.words) for row in entry.rows]
                self.assertEqual(len(rows), 5)
                self.assertEqual([str(r["数量"]) for r in rows], ["1", "1", "3", "1", "1"])
                self.assertEqual(rows[2]["部件名称"], "活动层板")
                self.assertTrue(all(r["厚(mm)"] in {"9", "18"} for r in rows))

    @unittest.skipUnless(find_spec("pypdfium2"), "PDF 测试需要 pypdfium2")
    def test_real_pdf_portrait_and_landscape(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "明细扫描.pdf"
            self.sample.save(
                path, resolution=180, save_all=True, append_images=[self.sample.rotate(90, expand=True)]
            )
            result = analyze_scan(path, engine=self.engine, stage=path.parent)
            self.assertEqual(len(result.latest), 10)
            self.assertEqual(len(Review.open(path.parent).items), 10)
            self.assertEqual([r["部件编号"] for r in result.latest], [f"G0{n}" for n in range(1, 6)] * 2)
            self.assertTrue(all(row.action == "待核" for row in prepare_lines(result.latest)))
