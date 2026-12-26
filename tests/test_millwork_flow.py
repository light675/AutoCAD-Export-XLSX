# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""模拟测试人工确认门槛与证据绑定。生产路径没有默认确认码。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import load_workbook

from drawing.millwork import workflow
from drawing.millwork.books import Report
from drawing.millwork.brief import read
from drawing.millwork.evidence import evidence, validate_review
from drawing.millwork.fields import example, template
from drawing.millwork.form import _read_doc, load_form, save_form, save_json
from drawing.millwork.inspection import Measure, Reading, compare
from drawing.parts_import import read_parts


class Folder(unittest.TestCase):
    def setUp(self):
        stage = tempfile.TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        self.out = Path(stage.name)


class Forms(Folder):
    def test_roundtrip(self):
        partial = template()
        partial["project"]["title"] = "尚未完成 & 现场<复核>"
        partial["cabinets"] = [{"id": "C03", "width": 0}, {"material": "板材 A"}, {}, {"doors": 2}]
        for data in (template(), example(), partial):
            doc = save_form(data, self.out / "需求书.docx")
            workbook = save_json(data, self.out / "需求书.json")
            self.assertEqual(read(load_form(doc)).digest, read(data).digest)
            self.assertEqual(read(load_form(workbook)).digest, read(data).digest)
            with ZipFile(doc) as z:
                xml = z.read("word/document.xml")
                self.assertIn(b"w:dropDownList", xml)
                self.assertGreaterEqual(xml.count(b"w:tag "), 142)
        self.assertEqual(len(list(self.out.glob("*.docx"))), 3)

    def test_invalid_and_modified_documents(self):
        d = example()
        d["cabinets"][0]["unknown"] = 5
        with self.assertRaises(ValueError):
            save_form(d, self.out / "x.docx")
        f = save_form(example(), self.out / "x.docx")
        with ZipFile(f) as z:
            xml = z.read("word/document.xml")
        for content in (
            xml.replace(b"wood/project/0/title", b"unknown"),
            xml.replace(b"wood/project/0/title", b"wood/project/0/notes"),
            xml.replace(b"<w:body>", b"<w:body><w:ins/>"),
            b"<!DOCTYPE a><a/>",
        ):
            with ZipFile(self.out / "bad.docx", "w") as z:
                z.writestr("word/document.xml", content)
            with self.assertRaises(ValueError):
                load_form(self.out / "bad.docx")
        with self.assertRaises(ValueError):
            _read_doc(b"test")


class Approval(Folder):
    def _sample(self):
        with (
            patch.object(workflow.secrets, "randbelow", return_value=1234567),
            patch.object(workflow, "proof", side_effect=self._proof),
        ):
            job = workflow.make_sample(example(), self.out, "C01", with_dwg=False)
        self.assertNotIn("01234567", repr(job.summary()))
        self.assertNotIn("0123 4567", (job.folder / workflow.RECEIPT).read_text("utf-8"))
        self.assertEqual(job.count, 16)
        self.assertEqual(job.phase, "待确认")
        return job.folder

    @staticmethod
    def _proof(selection, path, code):
        if code != "0123 4567":
            raise AssertionError("校样确认码格式异常。")
        path.write_bytes(b"synthetic proof for testing")

    def test_preview_scoped_to_verified_files(self):
        from drawing.millwork.sample_preview import load_sample

        sample = self._sample()
        plan = workflow.plan_house(example())
        view = load_sample(plan, sample)
        self.assertTrue(view.measured)
        self.assertFalse(view.report_id)
        self.assertEqual(len(view.boards), 16)
        self.assertEqual(len({b.panel.code for b in view.boards}), 16)
        self.assertEqual({b.piece.owner for b in view.boards}, {"C01"})
        self.assertCountEqual([b.position for b in view.boards], view.unit.positions)
        for board in view.boards:
            self.assertEqual(board.panel.hinge, board.position.hinge)
            self.assertEqual(board.piece.code, board.position.code)
        (sample / workflow.SAMPLE_DXF).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "已变化"):
            load_sample(plan, sample)

    def test_non_cabinet_and_single_module_preview(self):
        from drawing.millwork.sample_preview import load_sample

        for key, section, n in (("H01", "cladding", 4), ("T01", "casings", 4)):
            data = example()
            data["cabinets"] = []
            data["casings" if section == "cladding" else "cladding"] = []
            data[section] = data[section][:1]
            with patch.object(
                workflow, "proof", side_effect=lambda scope, path, **kw: path.write_bytes(b"proof")
            ):
                job = workflow.make_sample(data, self.out, key, with_dwg=False)
            plan = workflow.plan_house(data)
            view = load_sample(plan, job.folder)
            self.assertFalse(view.measured)
            self.assertLess(view.scope.count, plan.count)
            self.assertLessEqual(len(view.boards), n)
            for board in view.boards:
                self.assertEqual(
                    board.panel.size, (board.position.box.w, board.position.depth, board.position.box.h)
                )

    def test_fails_before_invoking_native(self):
        sample = self._sample()
        with patch.object(workflow.native, "ready", return_value=False) as ready:
            for code, name, yes in (
                ("", "张工", True),
                ("11234567", "张工", True),
                ("01234567", "", True),
                ("01234567", "张工", False),
                ("01234567", "张工", "true"),
            ):
                with self.assertRaises(ValueError):
                    workflow.deliver(example(), self.out, sample, code=code, reviewer=name, confirmed=yes)
            updated = example()
            updated["cabinets"][-1]["width"] += 10
            args = dict(code="0123 4567", reviewer="样例", confirmed=True)
            with self.assertRaisesRegex(ValueError, "需求书已经变化"):
                workflow.deliver(updated, self.out, sample, **args)
            ready.assert_not_called()
            with self.assertRaisesRegex(ValueError, "AutoCAD"):
                workflow.deliver(example(), self.out, sample, **args)
            ready.assert_called_once()
            (sample / workflow.SAMPLE_DXF).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "原确认失效"):
                workflow.deliver(example(), self.out, sample, **args)
            self.assertEqual(len(list(self.out.iterdir())), 1)

    def test_unedited_form_link_checked_before_and_after_work(self):
        sample = self._sample()
        path = save_form(example(), self.out / "客户核对版.docx")
        workflow._check_current(path, workflow.plan_house(example()))
        self.assertNotIn(str(self.out), (sample / workflow.RECEIPT).read_text("utf-8"))
        changed = example()
        changed["project"]["revision"] = "B03"
        path.write_bytes(save_form(changed, self.out / "修改.docx").read_bytes())
        with patch.object(workflow.native, "ready") as ready:
            with self.assertRaisesRegex(ValueError, "需求书已更改"):
                workflow.deliver(
                    example(),
                    self.out,
                    sample,
                    code="01234567",
                    reviewer="样例",
                    confirmed=True,
                    source_form=path,
                )
            with self.assertRaisesRegex(ValueError, "需求书已更改"):
                workflow.make_sample(example(), self.out, "T01", source_form=path)
            ready.assert_not_called()

        def mutate_during_work(selection, file, code):
            file.write_bytes(b"proof")
            path.write_bytes(b"changed")

        with patch.object(workflow, "proof", side_effect=mutate_during_work):
            with self.assertRaisesRegex(ValueError, "无法读取"):
                workflow.make_sample(changed, self.out, "T01", with_dwg=False, source_form=path)
        self.assertEqual([p for p in self.out.iterdir() if p.is_dir()], [sample])

    def test_record_and_sample_not_interchangeable(self):
        sample = self._sample()
        data = json.loads((sample / workflow.RECEIPT).read_text("utf-8"))
        data["files"]["../a"] = "0" * 64
        (sample / workflow.RECEIPT).write_text(json.dumps(data), "utf-8")
        with self.assertRaisesRegex(ValueError, "码不匹配"):
            workflow.deliver(example(), self.out, sample, code="01234567", reviewer="示例", confirmed=True)

    def test_incomplete_and_disk_failure(self):
        with self.assertRaises(ValueError):
            workflow.make_sample(template(), self.out, "T01")
        with patch.object(workflow, "proof", side_effect=OSError("磁盘模拟异常")):
            with self.assertRaises(OSError):
                workflow.make_sample(example(), self.out, "T01", with_dwg=False)
        self.assertFalse(list(self.out.iterdir()))


class Evidence(Folder):
    def setUp(self):
        super().setUp()
        a = Measure("G0001", "层板", 800, 520, 18, 2, ("AA",))
        b = Measure("G0001", "层板", 805, 520, 18, 2, ("BB", "BF"))
        self.audit = compare(Reading([a]), Reading([b]))
        self.audit.dxf_id = "1" * 64
        self.audit.dwg_id = "2" * 64
        self.info = evidence(self.audit)
        self.ident = self.info["audit_id"]
        self.note = {"code": "G0001", "conclusion": "一致", "reason": "=2+2"}

    def test_bound_and_paginated(self):
        self.assertEqual(self.info["summary"]["差异"], 1)
        self.assertEqual(self.info["rows"][0]["dwg"]["length"], 805)
        self.assertEqual(evidence(self.audit, offset=1)["rows"], [])
        with self.assertRaises(ValueError):
            evidence(self.audit, limit=90)
        for notes in (
            [],
            [self.note, self.note],
            [{}],
            [{**self.note, "code": "G0000"}],
            [{**self.note, "reason": ""}],
        ):
            with self.assertRaises(ValueError):
                validate_review(self.audit, self.ident, "测试模型", notes)
        self.audit.dwg_id = "3" * 64
        with self.assertRaises(ValueError):
            validate_review(self.audit, self.ident, "示例", [self.note])

    def test_model_does_not_override_discrepancy_or_inject_formulas(self):
        opinion = validate_review(self.audit, self.ident, "虚构测试", [self.note])
        one, two, cross = Report(self.audit, review=opinion).save(self.out)
        self.assertEqual(len(read_parts(one).rows), 1)
        self.assertEqual(len(read_parts(two).rows), 1)
        wb = load_workbook(cross)
        try:
            self.assertEqual(wb["逐项核对"]["B5"].value, "差异")
            self.assertEqual(wb["逐项核对"]["G5"].value, "一致")
            self.assertIn("+5.000", wb["逐项核对"]["F5"].value)
            self.assertEqual(wb["AI 复核"]["D5"].data_type, "s")
            self.assertEqual(wb["AI 复核"]["D5"].value, "=2+2")
        finally:
            wb.close()
