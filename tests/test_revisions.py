# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对照保持一一对应，无法判定的剩余项不冒充新增或减少。"""

import base64
import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from drawing import examples
from drawing.api import Project, compare_documents, export_comparison
from drawing.api.protocol import dispatch

HEADER = "编号,名称,长,宽,厚,数量,工艺,客户,图框句柄,单价"


class Revisions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.before = self.root / "before.csv"
        self.after = self.root / "after.csv"

    def compare(self, left, right):
        for doc, rows in ((self.before, left), (self.after, right)):
            doc.write_text("\n".join([HEADER, *rows]), encoding="utf8")
        data = compare_documents(self.before, self.after)
        for attr, doc in (("old", data.before), ("new", data.after)):
            self.assertCountEqual(
                [p.line for p in doc.parts], [getattr(c, attr).line for c in data.changes if getattr(c, attr)]
            )
        return data

    def test_reorder_and_normalize_without_losing_duplicates(self):
        a = "A,顶板,800,430,18,2,（前口）"
        b = "B,侧板,1800,410,18,1,"
        data = self.compare([a, b, a], [b, a.replace("（前口）", "(前口)"), a])
        self.assertEqual(data.counts, {"一致": 3})
        data = self.compare([a, b, a, a], [a, b, a])
        self.assertEqual(data.counts, {"一致": 3, "减少": 1})
        self.assertEqual(data.changed[0].old.name, "顶板")

    def test_many_to_many_ambiguous_no_arbitrary_matching(self):
        data = self.compare(
            ["A,侧板,1800,410,18,1", "A,侧板,1830,410,18,1"], ["A,侧板,1860,410,18,1", "A,侧板,1870,410,18,1"]
        )
        self.assertEqual(data.counts, {"待配对": 4})
        self.assertTrue(all((row.old is None) != (row.new is None) for row in data.changes))

    def test_ordered_dimensions_unit_cost_customer_and_casing(self):
        data = self.compare(
            ["g01号,层板,780,410,18,2,前口,甲,4F,10", "G02,底板,710,410,18,2,,乙"],
            ["G01,层板,410,780,18,3,后口,甲,4f,12", "G02,底板,710,410,18,2,,丙"],
        )
        self.assertEqual(data.counts, {"变更": 1, "减少": 1, "新增": 1})
        change = next(c for c in data.changed if c.status == "变更")
        self.assertEqual(change.fields, ("尺寸", "件数", "单价", "工艺"))
        self.assertTrue(any("多位客户" in w for w in data.warnings))

    def test_split_original_line_explains_additional_item(self):
        original = "工艺条 720*10*5=1 840*10*5=1"
        base = f"编号,名称,长,宽,厚,件数,原始行\nA,工艺条,720,10,5,1,{original}\n"
        self.before.write_text(base, encoding="utf8")
        self.after.write_text(base + f"A,工艺条,840,10,5,1,{original}\n", encoding="utf8")
        diff = compare_documents(self.before, self.after)
        self.assertEqual(diff.counts, {"一致": 1, "新增": 1})
        self.assertIn("拆分方式", diff.changed[0].reason)

    def test_status_movements_keep_original_source_keys_and_reasons(self):
        header = "编号,名称,长,宽,厚,数量,数量来源,处理\n"
        self.before.write_text(
            header + "N01,门板,600,400,18,1,,计入\n"
            "N02,层板,820,260,18,1,未写默认1,\n"
            "N03,顶板,760,460,18,2,,计入\n"
            "N04,后板,720,400,9,1,,待核\n",
            encoding="utf8",
        )
        self.after.write_text(
            header + "N03,顶板,760,460,18,2,,待核\n"
            "N02,层板,820,260,18,1,,计入\n"
            "N04,后板,720,400,9,1,,排除\n"
            "N05,侧板,850,350,18,2,,计入\n",
            encoding="utf8",
        )
        diff = compare_documents(self.before, self.after)
        self.assertEqual(
            diff.action_summary,
            {"before_included": 2, "after_included": 2, "changed": 3, "entered": 1, "left": 1, "other": 1},
        )
        self.assertEqual(len(diff.changed), 5)
        self.assertTrue(all(r.fields == ("处理",) for _, r in diff.action_changes))
        file = export_comparison(diff, self.root / "处理变化.xlsx")
        book = load_workbook(file)
        self.addCleanup(book.close)
        action = book["处理变化"]
        self.assertEqual(action.max_row, 7)
        for (key, r), line in zip(diff.action_changes, action.iter_rows(min_row=5), strict=True):
            self.assertEqual(line[0].value, key)
            sheet, cell = line[0].hyperlink.location.split("!")
            self.assertEqual(sheet, "'来源明细'")
            self.assertEqual(book["来源明细"][cell].value, key)
            self.assertEqual(line[5].value, r.old.action + " → " + r.new.action)
            if r.old.code == "N02":
                self.assertIn("未标件数", line[6].value)
                self.assertIn("未列件数来源", line[7].value)

        def upload(path):
            return {"filename": path.name, "data": base64.b64encode(path.read_bytes()).decode()}

        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            args = dict(
                before=upload(self.before), after=upload(self.after), actions_only=True, include_evidence=True
            )
            resp = dispatch("/v1/compare", args, Path(tmp))
            self.assertEqual(resp["action_summary"], diff.action_summary)
            self.assertEqual([r["number"] for r in resp["rows"]], [i for i, _ in diff.action_changes])
            self.assertTrue(any(r["before"]["quantity_source"] == "未写默认1" for r in resp["rows"]))
        with (
            tempfile.TemporaryDirectory(dir=self.root) as tmp,
            self.assertRaisesRegex(ValueError, "不能同时"),
        ):
            dispatch("/v1/compare", {**args, "include_same": True}, Path(tmp))

    def test_worksheets_can_differ(self):
        book = Workbook()
        book.active.title = "初稿"
        for sheet, n in ((book.active, 1), (book.create_sheet("复尺"), 3)):
            sheet.append(HEADER.split(","))
            sheet.append(["A", "背板", 880, 400, 9, n])
        path = self.root / "甲.xlsx"
        book.save(path)
        book.close()
        diff = compare_documents(
            path, path, Project(worksheet="初稿"), after_project=Project(worksheet="复尺")
        )
        self.assertEqual(diff.counts, {"变更": 1})
        self.assertEqual(diff.changed[0].fields, ("件数",))

    def test_demo_report_and_http(self):
        sample = examples.create_examples(self.root, "compare")
        a = sample / examples.OLD
        b = sample / examples.NEW
        diff = compare_documents(a, b)
        self.assertEqual(diff.counts, {"一致": 2, "减少": 1, "新增": 1, "变更": 2})

        def upload(path):
            return {"filename": path.name, "data": base64.b64encode(path.read_bytes()).decode()}

        with tempfile.TemporaryDirectory(dir=self.root) as work:
            result = dispatch(
                "/v1/compare", {"before": upload(a), "after": upload(b), "include_excel": True}, Path(work)
            )
            self.assertNotIn(str(self.root), json.dumps(result, ensure_ascii=False))
            self.assertEqual(len(result["rows"]), 4)
            self.assertEqual(result["counts"], diff.counts)
            self.assertTrue(base64.b64decode(result["file"]["data"]).startswith(b"PK"))
            self.assertFalse(result["truncated"])
            self.assertNotIn("raw", result["rows"][0]["before"])
        result = export_comparison(diff, self.root / "changes.xlsx")
        book = load_workbook(result)
        self.addCleanup(book.close)
        self.assertEqual(book.sheetnames, ["版次概览", "差异清单", "来源明细"])
        self.assertEqual(book.worksheets[1].max_row, 8)
        self.assertEqual(book.worksheets[2].max_row, 14)
        b.write_text("变更", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "重新对照"):
            export_comparison(diff, result)

    def test_report_safe_literals_no_differences_no_overwrite(self):
        left = ["A,=1+1,800,340,18,1,=2+2"]
        diff = self.compare(left, left)
        path = export_comparison(diff, self.root / "same.xlsx")
        other = export_comparison(diff, path)
        self.assertNotEqual(path, other)
        book = load_workbook(path)
        self.addCleanup(book.close)
        self.assertEqual(book.worksheets[1].max_row, 4)
        self.assertEqual(book.worksheets[2]["F5"].value, "=1+1")
        self.assertFalse(any(c.data_type == "f" for s in book for row in s for c in row))
