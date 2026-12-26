# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

import unittest

from cutlist_parser import (
    code_key,
    dimension_pair,
    extract_part_code,
    parse_block_cutlist,
    parse_valid_date,
)
from dxf_reader import clean_cad_text


class ParserTests(unittest.TestCase):
    def parts(self, line):
        rows, missed = parse_block_cutlist(line)
        self.assertEqual(missed, [])
        return [(r["L"], r["W"], r["T"], r["qty"]) for r in rows]

    def test_separate_thickness_is_local_and_preserves_units(self):
        for raw in ("840×330，厚18mm，数量2", "84×33cm 1.8cm厚=两件", "840*330 厚度：1.8cm=2"):
            self.assertEqual(self.parts(raw), [("840", "330", "18", 2)])
            self.assertIsNone(dimension_pair(raw))
        text = "备料 1800×500整宽板开两块5mm厚做板"
        self.assertEqual(parse_block_cutlist(text), ([], [text]))
        self.assertEqual(dimension_pair(text)["类别"], "备料说明")

    def test_pair_has_no_default_quantity_or_direction(self):
        size = dimension_pair("收边条 14×2cm")
        self.assertEqual([size[k] for k in ("尺寸一(mm)", "尺寸二(mm)", "标注数量")], [140, 20, ""])
        self.assertEqual(dimension_pair("B02 150×20=两件")["标注数量"], 2)
        for raw in ("-100*400", "150*20*?", "210×120±3", "410*380=1-3", "0*100", "400*200 和 500*300"):
            with self.subTest(raw=raw):
                self.assertIsNone(dimension_pair(raw))

    def test_dates_include_leap_years(self):
        for text in ("２０２４年２月２９日", "下单日期 2024.2.29", "20240229", "2024/02/29"):
            self.assertEqual(parse_valid_date(text), "20240229")
        for text in ("2025年2月29日", "20261131", "2025/00/01", "2025-02-30"):
            self.assertEqual(parse_valid_date(text), "")

    def test_cad_controls_and_ids(self):
        self.assertEqual(clean_cad_text(r"\U+5C42板\P%%c5%%p1"), "层板\nΦ5±1")
        self.assertEqual(code_key("bx0101-2号"), "BX0101-2")
        self.assertEqual(extract_part_code("WD-02、EL-02-03、R1200、LP02"), "")
        self.assertEqual(extract_part_code("ZB031号 门板"), "ZB031号")

    def test_formats(self):
        cases = {
            "拆单 １２００＊６００＊１８＝十二件": 12,
            "长1200×宽600×厚18 两块": 2,
            "1200×600×18=一百件": 100,
            "1200×600×18=两百零三根": 203,
            "1200×600×18=三百九十五片": 395,
            "120cm×60cm×18mm 数量：15件": 15,
            "1.2m×0.6m×18mm 共二十一张": 21,
            "120x60X1.8cm=2": 2,
            "厚18 * 宽600 * 长1200=一片": 1,
            "L1200 x W600 x T18=3pcs": 3,
            "侧板 (1200×600×18) × 2件": 2,
            "1200长*600宽*18厚\n=2": 2,
            "侧板 1,200×600×18，数量：2": 2,
            "L1,200×W600×T18 Qty=4": 4,
            "1,200x600x18\n件数：两件": 2,
        }
        for text, qty in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.parts(text), [("1200", "600", "18", qty)])
        self.assertEqual(self.parts("1500.25×140.75×12.5=2"), [("1500.25", "140.75", "12.5", 2)])

    def test_all_formulas_on_a_line(self):
        raw = "B01 收边条 1200*30*18=2 1150*30*18=2 600*30*18=1 一面好"
        rows, missed = parse_block_cutlist(raw)
        self.assertEqual([r["L"] for r in rows], ["1200", "1150", "600"])
        self.assertTrue(all(r["note"] == "一面好" and r["raw"] == raw and r["code"] == "B01" for r in rows))
        self.assertEqual(missed, [])
        rows, _ = parse_block_cutlist("B01 侧板 1200×500×18=2；D02 线条 1500×30×12=4")
        self.assertEqual([(r["code"], r["name"]) for r in rows], [("B01", "侧板"), ("D02", "线条")])

    def test_processing_features_and_unknown_quantity(self):
        self.assertEqual(self.parts("板底开250*55*5深的沉口\n开槽 150*20*7=2\n工艺缝 5*5"), [])
        self.assertEqual(self.parts("层板 900×400×18=1 开槽 40×10×8"), [("900", "400", "18", 1)])
        rows, _ = parse_block_cutlist("侧板 1200×500×18\n台面 1500×700×18×4")
        self.assertEqual(rows[0]["qty_src"], "未写默认1")
        self.assertIn("待核", rows[1]["qty_src"])

    def test_reject_invalid_values_and_partial_formulas(self):
        for text in (
            "800*500*18=0",
            "0*500*18=1",
            "-800*500*18",
            "800*500*18=-1",
            "800*500*18=2+1",
            "800*500*18=一百二件",
            "800*500=4",
            "800*500*18=待定",
            "1 200*500*18=2",
            "900~1200*600*18=1",
            "800*500*18=2~3",
            "800*500*18±1=2",
        ):
            with self.subTest(text=text):
                items, missed = parse_block_cutlist(text)
                self.assertEqual(items, [])
                self.assertEqual(missed, [text])
