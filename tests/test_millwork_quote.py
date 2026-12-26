# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""成品报价只依赖可回读的 DXF 和交付记录。此处模拟 DWG 结果，不要求安装 AutoCAD。"""

import json
import tempfile
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path

from drawing.api import quote_delivery
from drawing.millwork.books import Report, dxf_sample
from drawing.millwork.cad import create_dxf
from drawing.millwork.evidence import audit_id, validate_review
from drawing.millwork.fields import example
from drawing.millwork.form import save_json
from drawing.millwork.inspection import compare, read_formulas
from drawing.millwork.plan import plan_house
from drawing.millwork.projection import ViewAudit
from drawing.millwork.quotation import _rates
from drawing.millwork.workflow import BRIEF, DRAWING_DWG, DRAWING_DXF, _stamp
from drawing.offers.reader import read_offer
from drawing.parts_import import read_parts
from quote_data import prepare_lines, row_category

RATES = {"护墙板": ("平方", 130.5), "柜体": ("件", 42), "门套": ("米", 29.25)}


class MillworkQuoteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.input = self.root / "成品"
        self.output = self.root / "报价"
        self.input.mkdir()
        plan = self.plan = plan_house(example())
        save_json(plan.brief.data, self.input / BRIEF)
        for filename in (DRAWING_DWG, "全屋校对图.pdf", "03_交叉核验.xlsx"):
            (self.input / filename).write_bytes(b"fixture")
        path = create_dxf(plan, self.input / DRAWING_DXF, sample=False)
        digests = {p.name: _stamp(p) for p in self.input.iterdir()}
        actual = read_formulas(path)
        audit = self.audit = compare(actual, actual)
        audit.views = ViewAudit(100, 100, 10, (), ())
        audit.dxf_id = digests[DRAWING_DXF]
        audit.dwg_id = digests[DRAWING_DWG]
        self.record = dict(
            files=digests,
            brief_id=plan.brief.digest,
            summary=audit.summary(),
            dxf_id=audit.dxf_id,
            dwg_id=audit.dwg_id,
            audit_id=audit_id(audit),
        )
        self.save()

    def save(self):
        (self.input / "出图记录.json").write_text(json.dumps(self.record), encoding="utf-8")

    def feedback(self):
        notes = [
            {
                "code": p.code,
                "conclusion": "需复核" if p.code == "G0001" else "一致",
                "reason": "作废或改价？",
            }
            for p in self.plan.pieces
        ]
        return validate_review(self.audit, audit_id(self.audit), "测试", notes)

    def test_stock_previews_are_versioned_and_preserve_review_holds(self):
        import pypdfium2 as pdfium
        from openpyxl import load_workbook

        from drawing.api import StockOptions, preview_stock
        from drawing.millwork.stock_job import BOOK, PDF

        opt = StockOptions(3.2, 5, True, True)
        preview = preview_stock(self.input, opt, feedback=(self.audit, self.feedback()))
        self.assertEqual(preview.layout.placed, 54)
        self.assertCountEqual([h.blank.item.code for h in preview.layout.held], ["G0001", "G0001", "G0009"])
        path = preview.save(self.output)
        self.assertEqual((path / PDF).read_bytes(), preview.pdf)
        wb = load_workbook(path / BOOK)
        try:
            self.assertEqual(wb["暂未排入"].max_row, 7)
            self.assertEqual(wb["板件位置"].max_row, 58)
            self.assertIn("AI 建议复核", wb["暂未排入"]["I5"].value)
            self.assertEqual(wb["原板索引"]["A5"].hyperlink.location, "'板件位置'!B5")
            with pdfium.PdfDocument(preview.pdf) as doc:
                self.assertEqual(len(doc), len(preview.layout.sheets) + 2)
                self.assertEqual(wb["原板索引"]["H5"].value, 3)
        finally:
            wb.close()
        self.record["summary"]["图面差异"] = 1
        self.save()
        with self.assertRaisesRegex(ValueError, "试排"):
            preview_stock(self.input, opt)
        with self.assertRaisesRegex(ValueError, "变化"):
            preview.save(self.output)
        self.assertEqual(len(list(self.output.iterdir())), 1)

    def test_stock_preview_keeps_workbook_consistent_with_pdf(self):
        from drawing.api import StockOptions, preview_stock

        preview = preview_stock(self.input, StockOptions(3.2, 5))
        page = preview.layout.sheets[0]
        with self.assertRaises(AttributeError):
            page.placements = page.placements[::-1]
        with self.assertRaises(AttributeError):
            page.free.clear()
        preview.layout.plan.project["stock_length"] += 25
        with self.assertRaisesRegex(ValueError, "变化"):
            preview.save(self.output)
        self.assertFalse(self.output.exists())

    def test_prices_and_carry_over(self):
        before = {p.name: _stamp(p) for p in self.input.iterdir()}
        estimate = quote_delivery(self.input, self.output, rates=RATES, brief_id=self.plan.brief.digest)
        self.assertEqual(estimate.result.counts["subtotal_cents"], 299549)
        snapshot = read_offer(estimate.path)
        self.assertEqual(snapshot.offer.total, Decimal("2995.49"))
        self.assertEqual(snapshot.offer.identity.customer, "样例客户")
        self.assertEqual(snapshot.pending, 1)
        self.assertNotIn("G0009", {it.code for it in snapshot.offer.items})
        lines = prepare_lines(read_parts(estimate.path).rows)
        self.assertEqual(len(lines), 31)
        for line in lines:
            self.assertEqual((line.unit, line.source["_category_rate"]), RATES[line.category])
        self.assertIn("W01", lines[0].remark)
        self.assertIn("T01", lines[0].name)
        self.assertEqual(before, {p.name: _stamp(p) for p in self.input.iterdir()})
        blank = quote_delivery(self.input, self.output)
        self.assertNotEqual(estimate.path, blank.path)
        self.assertEqual(blank.result.counts["unpriced"], 30)
        self.assertEqual(read_offer(estimate.path).offer.total, snapshot.offer.total)

    def test_review_cannot_exclude_or_price(self):
        feedback = (self.audit, self.feedback())
        estimate = quote_delivery(self.input, self.output, rates=RATES, feedback=feedback)
        self.assertEqual(estimate.result.counts["excluded"], 0)
        self.assertEqual(read_offer(estimate.path).pending, 2)
        self.assertEqual(estimate.result.counts["subtotal_cents"], 287182)
        self.audit.dwg_id = "f" * 64
        with self.assertRaisesRegex(ValueError, "同一对图纸"):
            quote_delivery(self.input, self.output, feedback=feedback)

    def test_mismatches_block_automatic_inclusion(self):
        self.record["summary"]["图面差异"] = 1
        self.save()
        estimate = quote_delivery(self.input, self.output, rates=RATES)
        self.assertEqual(estimate.result.counts["pending"], 31)
        with self.assertRaisesRegex(ValueError, "没有已计入"):
            read_offer(estimate.path)
        with self.assertRaisesRegex(ValueError, "版本不同"):
            quote_delivery(self.input, self.output, brief_id="other")

    def test_remeasure_supplements_missing_views_only(self):
        self.record["summary"].pop("图面差异")
        self.save()
        self.assertEqual(quote_delivery(self.input, self.output).result.counts["pending"], 31)
        completed = quote_delivery(self.input, self.output, measurement=self.audit)
        self.assertEqual(completed.result.counts["pending"], 1)
        self.assertTrue(any(row["问题类型"] == "已补充图面核验" for row in completed.result.issues))
        self.record["summary"]["图面差异"] = 2
        self.save()
        blocked = quote_delivery(self.input, self.output, measurement=self.audit)
        self.assertEqual(blocked.result.counts["pending"], 31)
        self.audit.dwg_id = "other"
        with self.assertRaisesRegex(ValueError, "同一对图纸"):
            quote_delivery(self.input, self.output, measurement=self.audit)

    def test_changed_during_generation_is_never_published(self):
        def change(message):
            if "回读报价台账" in message:
                (self.input / DRAWING_DWG).write_bytes(b"changed")

        with self.assertRaisesRegex(ValueError, "已发生变化"):
            quote_delivery(self.input, self.output, rates=RATES, progress=change)
        self.assertFalse(list(self.output.iterdir()))

    def test_two_sheet_imports_and_partial_sample(self):
        reports = Report(self.audit, self.plan, self.feedback()).save(self.input)
        for path in reports[:2]:
            lines = prepare_lines(read_parts(path).rows)
            self.assertEqual(Counter(x.category for x in lines), {"护墙板": 11, "柜体": 16, "门套": 4})
            self.assertIn("W01", lines[0].remark)
            self.assertEqual(lines[0].frame, "T01")
            self.assertEqual({x.code for x in lines if x.action == "待核"}, {"G0001", "G0009"})
        sample = self.plan.sample("T01")
        path = dxf_sample(self.input / "试画.xlsx", sample, sample.expected())
        items = prepare_lines(read_parts(path).rows)
        self.assertTrue(items)
        self.assertTrue(all(item.action == "待核" and "试画" in item.reason for item in items))

    def test_old_numbering_and_rate_limits(self):
        m = {"部件编号": "G0001", "部件名称": "护墙板"}
        self.assertEqual(row_category(m), "G 定制柜体")
        self.assertEqual(row_category(dict(m, 文字图层="AX-PART")), "护墙板")
        self.assertEqual(_rates({"门套": ("米", 0)}, RATES), {"门套": ("米", 0)})
        for v in (True, -1, 1 / 3, 10**9, "23", float("nan"), float("inf")):
            with self.assertRaisesRegex(ValueError, "单价"):
                _rates({"门套": ("米", v)}, RATES)
        with self.assertRaisesRegex(ValueError, "构件大类"):
            _rates({"其他": ("件", 4)}, RATES)
        with self.assertRaisesRegex(ValueError, "请选择"):
            _rates({"门套": ("套", 2)}, RATES)
