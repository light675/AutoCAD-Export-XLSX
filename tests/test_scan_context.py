# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""标题关联不影响数字与金额。空白、跨栏、低分及同段多编号均需保守处理。"""

from __future__ import annotations

import unittest
from importlib.util import find_spec

from drawing.scans.pipeline import append_page
from drawing.scans.rows import without_fragments
from drawing.scans.types import ScanPage, Word
from export_factory_csv import ExportTables
from quote_data import prepare_lines


def block(*values, x=40, score=0.98, spacing=49):
    return [
        Word(value, score, x, 24 + n * spacing, x + 296, 54 + n * spacing) for n, value in enumerate(values)
    ]


def parse(values, dividers=()):
    tables = ExportTables()
    append_page(tables, ScanPage(1, 900, 620, values, dividers=dividers))
    return tables


class TestContext(unittest.TestCase):
    def test_traceable_title_supplies_only_names_and_codes(self):
        words = block("G01 玄关柜", "侧板 1400×300×18=2", "1200×400×18", "G04 底板", "600×350×18=3")
        data = parse(words)
        rows = data.latest
        self.assertEqual([r["部件编号"] for r in rows], ["G01", "G01", "G04"])
        self.assertEqual([r["部件名称"] for r in rows], ["玄关柜 / 侧板", "玄关柜 / 侧板", "底板"])
        self.assertEqual([r["数量"] for r in rows], [2, "", 3])
        self.assertEqual(rows[0]["原始行"], "侧板 1400×300×18=2")
        self.assertTrue(all(x.action == "待核" for x in prepare_lines(rows)))
        self.assertEqual(data.ocr_lines[2]["关联标注"], "P001-0001、P001-0002")
        self.assertEqual(data.ocr_lines[4]["关联标注"], "P001-0004")

    def test_different_columns_keep_their_own_codes(self):
        left = block("A01 左侧板", "1410×400×18=2", x=30)
        right = block("G03 右侧板", "1440×400×18=1", x=526)
        result = parse(left + right).latest
        self.assertEqual(
            [(r["部件编号"], r["部件名称"]) for r in result], [("A01", "左侧板"), ("G03", "右侧板")]
        )

    def test_no_title_across_conflicting_or_uncertain_evidence(self):
        part = "960×400×18=2"
        samples = [
            block("A01 侧板", "A02 门板", part),
            block("A01 A02 侧板", part),
            block("A01 侧板", "客户信息", part),
            block("A01 侧板", "安装需预留背板槽", part),
            block("A01 侧板", part, spacing=125),
            block("A01 侧板", part, score=0.45),
            [*block("A01 侧板"), Word(part, 0.9, 300, 75, 585, 105)],
        ]
        for lines in samples:
            with self.subTest(lines=lines):
                item = parse(lines).latest[-1]
                self.assertEqual(item["部件编号"], "")
                self.assertEqual(item["部件名称"], "")

    def test_column_divider_applies_only_under_title(self):
        values = block("K01 底板", "850×440×18=1")
        self.assertEqual(parse(values, [(0, 64, 410)]).latest[0]["部件编号"], "")
        self.assertEqual(parse(values, [(500, 64, 880)]).latest[0]["部件编号"], "K01")
        self.assertEqual(parse(values, None).latest[0]["部件编号"], "")

    def test_no_borrowing_from_another_page(self):
        tables = ExportTables()
        append_page(tables, ScanPage(1, 400, 400, block("B01 顶板")))
        append_page(tables, ScanPage(2, 400, 400, block("950×340×18=1")))
        self.assertFalse(tables.latest[0]["部件编号"])

    def test_fragments_require_matching_text_and_geometry(self):
        main = Word("A01 书柜收边条", 0.93, 57, 252, 427, 290)
        fragment = Word("条", 0.99, 395, 249, 431, 293)
        self.assertEqual(without_fragments([fragment, main]), [main])
        separate = Word("条", 0.99, 440, 249, 476, 293)
        unrelated = Word("2", 0.99, 395, 249, 431, 293)
        self.assertCountEqual(without_fragments([separate, main, unrelated]), [separate, main, unrelated])

    @unittest.skipUnless(find_spec("cv2"), "需要图像识别依赖")
    def test_horizontal_barriers_preserved_before_ocr(self):
        import numpy as np

        from drawing.scans.imaging import horizontal_dividers

        gray = np.full((160, 540), 255, dtype=np.uint8)
        gray[62:66, 10:444] = 0
        for source in [gray, 255 - gray]:
            separators = horizontal_dividers(source)
            self.assertEqual(len(separators), 1)
            result = parse(block("B01 顶板", "900×400×18=1"), separators)
            self.assertFalse(result.latest[0]["部件编号"])


class JoinedFormulas(unittest.TestCase):
    def test_unresolved_digits_do_not_create_a_large_order(self):
        for text in ("收口条 220*10*8=13200*10*8=1", "80×20×6=21320×20×6=180×20×6=2"):
            with self.subTest(text=text):
                result = parse(block(text))
                self.assertFalse(result.latest)
                self.assertIn("连写", result.ocr_lines[0]["核查提示"])
        result = parse(block("收口条 220*10*8=1 3200*10*8=1"))
        self.assertEqual([p["数量"] for p in result.latest], [1, 1])

    @unittest.skipUnless(find_spec("cv2"), "需要图像识别依赖")
    def test_only_identical_repeated_readings_can_split(self):
        import numpy as np

        from drawing.scans.spacing import separate

        image = np.full((40, 500, 3), 255, dtype=np.uint8)
        image[5:35, 10:230] = 0
        image[5:35, 270:490] = 0
        item = Word("门条760×50×12=21080×50×12=3", 0.93, 0, 0, 500, 40)

        def reader(crop, boxes):
            self.assertEqual(len(boxes), 2)
            return [Word(t, 0.9, *b.box) for t, b in zip(("门条760×50×12=2", "1080×50×12=3"), boxes)]

        spaced = separate(item, image, reader)
        self.assertEqual(spaced.text, "门条760×50×12=2 1080×50×12=3")
        self.assertEqual(spaced.score, 0.9)
        records = parse([spaced]).latest
        self.assertEqual([r["数量"] for r in records], [2, 3])
        self.assertEqual([r["长(mm)"] for r in records], ["760", "1080"])
        changed = Word("门条760×50×12=31080×50×12=3", 0.96, *item.box)
        self.assertIs(separate(changed, image, reader), changed)
        self.assertIs(separate(item, image, lambda *args: []), item)
        image.fill(255)
        self.assertIs(separate(item, image, reader), item)
