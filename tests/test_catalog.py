# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""目录与板件的对照范围互斥，完整保留两侧真实内容。"""

import base64
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import ezdxf
from openpyxl import load_workbook

from drawing import examples
from drawing.api import compare_documents, export_comparison
from drawing.api.protocol import dispatch
from drawing.revisions.catalog import compare_catalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        folder = examples.create_examples(self.root, "catalog")
        self.old = folder / examples.CATALOG_OLD
        self.new = folder / examples.CATALOG_NEW

    def test_full_roundtrip(self):
        data = compare_documents(self.old, self.new)
        self.assertEqual(data.counts, {"一致": 2, "变更": 3, "新增": 1, "减少": 1})
        self.assertEqual(data.before.count, data.after.count)
        self.assertEqual(
            data.scope["sections"]["材料表"], {"before": 2, "after": 2, "counts": {"变更": 1, "一致": 1}}
        )
        self.assertEqual({f for c in data.changes for f in c.fields}, {"图名", "规格", "原始标注"})
        for doc, attr in ((data.before, "old"), (data.after, "new")):
            self.assertCountEqual(doc.catalog, [getattr(r, attr) for r in data.changes if getattr(r, attr)])
        self.assertFalse(data.action_summary)
        with self.assertRaisesRegex(ValueError, "计价"):
            data.numbered(actions_only=True)
        target = export_comparison(data, self.root / "对照.xlsx")
        book = load_workbook(target)
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ["目录核对", "逐项对照", "来源明细"])
        self.assertEqual([s.max_row for s in book.worksheets[1:]], [11, 16])
        for row in book["来源明细"].iter_rows(min_row=5):
            target = row[0].hyperlink.location.split("!")[1]
            self.assertEqual(row[0].value, book["逐项对照"][target].value)
        self.old.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "发生变化"):
            export_comparison(data, self.root / "过期.xlsx")
        self.assertFalse((self.root / "过期.xlsx").exists())

    def test_duplicate_code_and_unstable_handle(self):
        d = compare_documents(self.old, self.new)
        left = [x for x in d.before.catalog if x.code == "WD-02"][0]
        right = [x for x in d.after.catalog if x.code == "WD-02"][0]
        a = replace(d.before, catalog=(left, replace(left, line=3)))
        b = replace(d.after, catalog=(right, replace(left, line=2, handle="ZZ")))
        result = compare_catalog(a, b)
        self.assertEqual(result.counts, {"待配对": 2, "一致": 1})
        self.assertTrue(any("定位信息不同" in s for s in result.warnings))
        old, new = d.before.catalog[-1], d.after.catalog[-1]
        self.assertFalse(new.code)
        for other in (replace(new, position="X 0 Y 1"), replace(new, handle="AA"), replace(new, handle="")):
            result = compare_catalog(replace(a, catalog=(old,)), replace(b, catalog=(other,)))
            self.assertEqual(result.counts, {"待配对": 2})
        result = compare_catalog(replace(a, catalog=(old,)), replace(b, catalog=(replace(old, handle="AA"),)))
        self.assertEqual(result.counts, {"一致": 1})

    def test_mixed_scope_is_not_silently_dropped(self):
        doc = ezdxf.readfile(self.new)
        doc.modelspace().add_text("G01 顶板 850*550*18=2", dxfattribs={"insert": (0, -500), "height": 10})
        doc.saveas(self.new)
        with self.assertRaisesRegex(ValueError, "范围不同"):
            compare_documents(self.old, self.new)
        diff = compare_documents(self.old, self.new, catalog_only=True)
        self.assertEqual(len(diff.changes), 7)
        self.assertIn("1 行板件未比较", " ".join(diff.warnings))
        self.assertFalse(compare_documents(self.new, self.new).is_catalog)
        csv = self.root / "表.csv"
        csv.write_text("编号,名称,长,宽,厚,数量\nA,侧板,700,300,18,1\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "DXF"):
            compare_documents(self.old, csv, catalog_only=True)

    def test_api_counts_and_privacy(self):
        def payload(f):
            return dict(filename=f.name, data=base64.b64encode(f.read_bytes()).decode())

        args = dict(before=payload(self.old), after=payload(self.new), catalog_only=True)
        for verbose in [False, True]:
            with tempfile.TemporaryDirectory() as d:
                resp = dispatch(
                    "/v1/compare",
                    {**args, "include_evidence": verbose, "include_same": verbose, "include_excel": verbose},
                    Path(d),
                )
                self.assertEqual(resp["mode"], "catalog")
                self.assertEqual(len(resp["rows"]), 7 if verbose else 5)
                self.assertEqual("handle" in resp["rows"][0]["before"], verbose)
                self.assertEqual("file" in resp, verbose)
                self.assertNotIn(str(self.root), str(resp))
        for extras in [{"catalog_only": "false"}, {"actions_only": True}]:
            with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
                dispatch("/v1/compare", {**args, **extras}, Path(d))

    def test_formula_like_sheet_titles_stay_literal(self):
        doc = ezdxf.readfile(self.old)
        next(e for e in doc.modelspace().query("TEXT") if e.dxf.text == "平面布置图").dxf.text = "=1+1"
        doc.saveas(self.old)
        data = compare_documents(self.old, self.new)
        path = export_comparison(data, self.root / "原文.xlsx")
        book = load_workbook(path)
        self.addCleanup(book.close)
        cells = [c for ws in book for row in ws for c in row]
        self.assertTrue(any(c.value == "=1+1" for c in cells))
        self.assertFalse(any(c.data_type == "f" for c in cells))
