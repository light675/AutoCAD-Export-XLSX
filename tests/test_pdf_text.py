# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""PDF 测试文件只含程序构造的文本和标准字体，无外部依赖或图纸。"""

from __future__ import annotations

import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from desktop_models import Project
from drawing.api.schema import Invalid, project_from
from drawing.pipeline import export_to_stage
from drawing.scans.pages import frames
from drawing.scans.pipeline import analyze_scan
from drawing.scans.review import Review
from drawing.scans.types import ScanSettings
from quote_data import prepare_lines


def sample_pdf(*, mode=0, rotation=0, color=0):
    """生成一张 2 行 × 6 列明细页，可选不可见、有旋转或纯白色文字。"""
    ops = [f"{color} g"]
    for y, words in (
        (160, ("ID", "Name", "Length", "Width", "Thickness", "Qty")),
        (132, ("T01", "Shelf", "860", "400", "18", "1")),
        (104, ("T02", "Top", "900", "420", "18", "3")),
    ):
        for i, word in enumerate(words):
            x = 22 + 90 * i
            ops.append(f"BT /F1 12 Tf {mode} Tr {x} {y} Td ({word}) Tj ET")
    stream = "\n".join(ops) + "\n"
    chunks = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 560 200] /Rotate {rotation} "
        "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}endstream",
    ]
    pdf = "%PDF-1.5\n"
    entries = ["0000000000 65535 f "]
    for i, content in enumerate(chunks, start=1):
        entries.append(f"{len(pdf):010d} 00000 n ")
        pdf += f"{i} 0 obj\n{content}\nendobj\n"
    index = len(pdf)
    pdf += f"xref\n0 {len(entries)}\n" + "\n".join(entries)
    pdf += f"\ntrailer\n<< /Size {len(entries)} /Root 1 0 R >>\nstartxref\n{index}\n%%EOF"
    return pdf.encode("ascii")


@unittest.skipUnless(find_spec("pypdfium2"), "原生 PDF 测试需要扫描依赖")
class TextLayer(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.root = Path(base.name)
        self.path = self.root / "test.pdf"
        self.path.write_bytes(sample_pdf())

    def test_selectable_table_requires_no_inference_and_keeps_native_coords(self):
        with patch("drawing.scans.pipeline._engine", side_effect=AssertionError("不需要调用 OCR")):
            tables = analyze_scan(self.path)
        self.assertEqual(len(tables.latest), 2)
        self.assertEqual([r["部件编号"] for r in tables.latest], ["T01", "T02"])
        self.assertEqual([r["部件名称"] for r in tables.latest], ["Shelf", "Top"])
        self.assertEqual([r["数量"] for r in tables.latest], ["1", "3"])
        self.assertTrue(all(t.action == "待核" for t in prepare_lines(tables.latest)))
        self.assertTrue(all(cell["置信度"] is None for cell in tables.ocr_cells))
        self.assertTrue(all(row["置信度"] is None for row in tables.ocr_lines))
        self.assertTrue(all(0 <= cell["上"] < cell["下"] < 612 for cell in tables.ocr_cells))
        self.assertLess(tables.ocr_lines[1]["上"], tables.ocr_lines[2]["上"])

    def test_hidden_text_and_forced_or_rotated_pages_fall_back_to_pixels(self):
        for options in [{"mode": 3}, {"rotation": 90}, {"color": 1}]:
            with self.subTest(**options):
                self.path.write_bytes(sample_pdf(**options))
                self.assertFalse(list(frames(self.path, ScanSettings()))[0][-1])
        self.path.write_bytes(sample_pdf())
        for opt in (ScanSettings(pdf_text=False), ScanSettings(rotation="270")):
            self.assertFalse(list(frames(self.path, opt))[0][-1])

    def test_export_keeps_the_reader_identified_until_manual_review(self):
        result = export_to_stage(self.path, self.root, Project())
        self.assertEqual(result.counts["pending"], 2)
        session = Review.open(self.root)
        self.assertEqual(session.pages[1]["读取方式"], "PDF 文字层")
        self.assertTrue(session.image(1).is_file())
        self.assertEqual(len(session.items), 2)
        book = load_workbook(self.root / result.workbook, read_only=True)
        self.addCleanup(book.close)
        self.assertIn("扫描页索引", book.sheetnames)
        self.assertIn("扫描原文", book.sheetnames)
        reviewed = session.export(self.root / "复核.xlsx", session.items, Project(), self.path.name)
        self.assertTrue(reviewed.is_file())

    def test_api_rejects_ambiguous_switches(self):
        self.assertFalse(project_from({"scan": {"pdf_text": False}}, self.root).scan.pdf_text)
        with self.assertRaises(Invalid):
            project_from({"scan": {"pdf_text": "False"}}, self.root)
