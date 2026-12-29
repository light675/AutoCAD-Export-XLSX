# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""图纸出表拆分前后共用的行号、计价、暂存与输出约定。"""

from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from openpyxl import load_workbook

import desktop_checks
import desktop_engine
from desktop_models import DEMO_NAME, Project, Result
from drawing import documents, pipeline

DATA = (
    "编号,名称,规格,数量,单位,单价\n"
    "A10,侧板,500*500*18,1,平方,4.02\n"
    "A2,背板,600*400*9,2,件,0\n"
    "A3,,800*300*18,1,件,30\n"
).encode("utf-8-sig")


class ConversionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "顺序.csv"
        self.source.write_bytes(DATA)
        self.output = self.root / "输出"
        self.output.mkdir()

    def test_sorted_quotes_keep_original_records_prices_and_issue_locations(self):
        project = Project(save_csv=True)
        parsed = pipeline.parse(self.source, project)
        self.assertIsInstance(parsed, pipeline.Parsed)
        self.assertIs(parsed.project, project)
        self.assertEqual(parsed.table_format, "CSV")
        lines = parsed.check()
        self.assertEqual([line.code for line in lines], ["A2", "A3", "A10"])
        for line, index in zip(lines, [1, 2, 0], strict=True):
            self.assertIs(line.source, parsed.tables.latest[index])
        totals, prices = desktop_checks.price_snapshot(lines, project.prices)
        self.assertEqual(totals, {"unpriced": 0, "subtotal_cents": 101})
        self.assertEqual([p[2] for p in prices], ["0.00", "", "1.01"])
        self.assertTrue(any("第 11 行" in i["详细说明"] for i in parsed.tables.issues))
        preview = documents.analyze(self.source, project)
        self.assertEqual([r["quote_row"] for r in preview["rows"]], [12, 10, 11])
        self.assertEqual([r["id"] for r in preview["rows"]], ["S1R1", "S1R2", "S1R3"])
        result = pipeline.write(parsed, lines, self.output)
        self.assertEqual(result.counts, preview["counts"])
        self.assertFalse((self.output / "CSV").exists())
        book = load_workbook(self.output / result.workbook)
        try:
            self.assertIn("项目与核查概览", book.sheetnames)
            self.assertIn("报价", "".join(book.sheetnames))
        finally:
            book.close()
        self.assertEqual(self.source.read_bytes(), DATA)

    def test_demo_with_locator_and_csv_uses_desktop_entry(self):
        self.assertIs(desktop_engine.ExportFolder, pipeline.ExportFolder)
        self.assertIs(desktop_engine.export_to_stage, pipeline.export_to_stage)
        events = []
        result = desktop_engine.export_to_stage(
            None, self.output, Project(save_csv=True), events.append, with_locator=True
        )
        self.assertEqual(result.filename, DEMO_NAME)
        self.assertTrue((self.output / DEMO_NAME).is_file())
        self.assertTrue((self.output / result.workbook).is_file())
        self.assertTrue(list((self.output / "CSV").glob("*.csv")))
        self.assertTrue(result.locator)
        self.assertEqual(len(result.sources), result.counts["total"])
        self.assertLess(events.index("核对版本、尺寸、数量与客户资料"), events.index("写入 CSV 明细"))
        self.assertEqual(events[-1], "整理核查结果与预览")

    def test_input_errors_do_not_commit_output(self):
        with self.assertRaisesRegex(ValueError, "内置示例需要输出目录"):
            pipeline.parse(None, Project())
        for name, data, error, reason in (
            ("缺失.csv", None, FileNotFoundError, "找不到"),
            ("空.csv", b"", ValueError, "文件为空"),
            ("不支持.dat", b"x", ValueError, "请选择"),
        ):
            with self.subTest(name=name):
                source = self.root / name
                if data is not None:
                    source.write_bytes(data)
                with self.assertRaisesRegex(error, reason):
                    documents.export_document(source, self.output)
                self.assertEqual(list(self.output.iterdir()), [])

    def test_failed_workbook_write_removes_only_staging(self):
        saved = self.output / "已完成.xlsx"
        saved.write_bytes(b"prior")

        def fail(_source, _rows, book, **_kwargs):
            book.write_bytes(b"partial")
            raise OSError("写入中断")

        with patch("csv_to_quote_xlsx.create_workbook", side_effect=fail):
            with self.assertRaisesRegex(OSError, "写入中断"):
                documents.export_document(self.source, self.output)
        self.assertEqual(list(self.output.iterdir()), [saved])
        self.assertEqual(saved.read_bytes(), b"prior")
        self.assertEqual(self.source.read_bytes(), DATA)

    def test_concurrent_commits_preserve_previous_folder_and_both_results(self):
        previous = self.output / "顺序_导出"
        previous.mkdir()
        (previous / "原件").write_bytes(b"original")
        ready = Barrier(2, timeout=10)

        def commit(marker):
            folder = pipeline.ExportFolder(self.output)
            try:
                result = Result(self.source.name, "明细.xlsx", {})
                with self.assertRaisesRegex(OSError, "未找到"):
                    folder.finish(result)
                (folder.path / result.workbook).write_bytes(marker)
                ready.wait()
                dest = folder.finish(result)
                self.assertEqual(Path(result.folder), dest)
                return dest / result.workbook
            finally:
                folder.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            books = list(pool.map(commit, [b"one", b"two"]))
        self.assertNotEqual(*books)
        self.assertEqual([book.read_bytes() for book in books], [b"one", b"two"])
        self.assertEqual((previous / "原件").read_bytes(), b"original")
        self.assertEqual(len(list(self.output.iterdir())), 3)
