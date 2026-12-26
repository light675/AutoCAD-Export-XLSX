# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""模型、手工判断和图纸证据相互独立。全套校验通过才创建新目录。"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from drawing.ai_transport import Config, ProviderError
from drawing.dwg import _fingerprint
from drawing.millwork.assistant import batches, request_review, review_workspace
from drawing.millwork.evidence import audit_id
from drawing.millwork.inspection import Measure, Reading, compare
from drawing.millwork.workflow import DRAWING_DWG, DRAWING_DXF, review_pair


def pair(count=11):
    left = [Measure(f"G{i:04}", "立板", 2100, 350, 18, 1) for i in range(1, count + 1)]
    right = left.copy()
    if left:
        right[0] = replace(left[0], thickness=20)
    audit = compare(Reading(left), Reading(right))
    audit.dxf_id, audit.dwg_id = "1" * 64, "2" * 64
    return audit


def answers(config, prompt, body, name, schema):
    notes = [{"code": p["code"], "conclusion": "一致", "reason": "=1+1"} for p in json.loads(body)["parts"]]
    return {"notes": notes[::-1]}


class AssistedReviewTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.input = self.root / "输入"
        self.input.mkdir()
        self.output = self.root / "输出"
        self.files = (self.input / DRAWING_DXF, self.input / DRAWING_DWG)
        for i, f in enumerate(self.files):
            f.write_bytes(bytes([i]))
        self.cfg = Config("http://127.0.0.1:8080/v1", "测试模型")
        self.audit = pair()
        self.audit.dxf_id, self.audit.dwg_id = (_fingerprint(f).hex() for f in self.files)

    def test_requires_explicit_consent_and_minimizes_data(self):
        self.audit.formulas.errors.append("不应出现在请求里的项目名称")
        with patch("drawing.millwork.assistant.complete", side_effect=answers) as provider:
            for state in (None, 1, False, "yes"):
                with self.assertRaises(ProviderError):
                    request_review(self.cfg, self.audit, consent=state)
            provider.assert_not_called()
            result = request_review(self.cfg, self.audit, consent=True)
            self.assertEqual(len(result["notes"]), 11)
            self.assertEqual(provider.call_count, 2)
            sent = provider.call_args_list[0].args[2]
            self.assertNotIn("项目名称", sent)
            self.assertNotIn(self.audit.dwg_id, sent)
            self.assertNotIn("差异", sent)
            data = json.loads(sent)
            self.assertEqual(data["unverified_count"], 1)
            self.assertEqual(data["parts"][0]["dwg"]["mm"], [2100, 350, 20])
            self.assertEqual(result["audit_id"], audit_id(self.audit))

    def test_bad_batches_and_out_of_range(self):
        for bad, limit in [(pair(0), 5), (pair(481), 2), (self.audit, True), (self.audit, 17)]:
            with self.assertRaises(ValueError):
                batches(bad, limit)
        batches_in = batches(self.audit)
        good = [answers(None, "", b.text, "", {}) for b in batches_in]
        for bad in (
            {},
            {"notes": []},
            {"notes": [None] * 3},
            {"notes": good[1]["notes"][:-1]},
            {"notes": good[0]["notes"][:3]},
            {"notes": [good[1]["notes"][0]] * 3},
            {**good[1], "approve": True},
        ):
            with patch("drawing.millwork.assistant.complete", side_effect=[good[0], bad]):
                with self.assertRaises(ProviderError):
                    request_review(self.cfg, self.audit, consent=True)
        self.assertFalse(self.output.exists())

    def test_disagreement_survives_and_references_resolve(self):
        with patch("drawing.millwork.assistant.complete", side_effect=answers):
            review = request_review(self.cfg, self.audit, consent=True)
        with patch("drawing.millwork.workflow.inspect_pair", return_value=self.audit):
            job = review_pair(*self.files, self.output, review=review, include_project=True)
            self.assertEqual(job.verification["差异"], 1)
            self.assertEqual(job.verification["结论冲突"], 1)
            self.assertFalse(job.verification["两路一致"])
            self.assertFalse(job.brief_id)
            book = load_workbook(next(job.folder.glob("03*.xlsx")))
            self.addCleanup(book.close)
            verdict = book["AI 复核"]
            self.assertEqual(verdict["B5"].value, "差异")
            self.assertEqual(verdict["C5"].value, "一致")
            self.assertEqual(verdict["D5"].data_type, "s")
            self.assertIn("20 mm", verdict["E5"].value)
            self.assertEqual(verdict["F5"].value, "结论冲突")
            home = book["核验概览"]
            self.assertIn("G0001", home["B15"].value)
            for row in home.iter_rows():
                for c in row:
                    if c.hyperlink:
                        self.assertIn(c.hyperlink.location.split("!")[0].strip("'"), book.sheetnames)
            self.assertEqual(home["E17"].hyperlink.location, "'AI 复核'!A1")
            self.files[1].write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "图纸发生变化"):
                review_pair(*self.files, self.output, review=review)
        self.assertEqual(list(self.output.iterdir()), [job.folder])

    def test_reopen_verified_delivery_without_running_autocad(self):
        from drawing.millwork.archive import reopen_delivery
        from drawing.millwork.fields import example
        from drawing.millwork.form import save_json
        from drawing.millwork.plan import plan_house
        from drawing.millwork.workflow import BRIEF

        plan = plan_house(example())
        save_json(plan.brief.data, self.input / BRIEF)
        pdf = self.input / "全屋校对图.pdf"
        pdf.write_bytes(b"pdf fixture")
        (self.input / "03_交叉核验.xlsx").write_bytes(b"xlsx fixture")
        digests = {p.name: _fingerprint(p).hex() for p in self.input.iterdir()}
        receipt = dict(
            files=digests,
            brief_id=plan.brief.digest,
            summary=compare(plan.expected(), plan.expected()).summary(),
            dxf_id=digests[DRAWING_DXF],
            dwg_id=digests[DRAWING_DWG],
        )
        path = self.input / "出图记录.json"
        path.write_text(json.dumps(receipt), encoding="utf-8")
        before, job = reopen_delivery(self.input)
        self.assertEqual(before.brief.digest, plan.brief.digest)
        self.assertEqual(job.count, plan.count)
        self.assertTrue(job.verification["两路一致"])
        pdf.write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "已发生变化"):
            reopen_delivery(self.input)

    def test_read_feedback_schema_and_id(self):
        from drawing.millwork.evidence import checked_feedback, read_feedback

        path = self.input / "AI复核意见.json"
        with patch("drawing.millwork.assistant.complete", side_effect=answers):
            reply = request_review(self.cfg, self.audit, consent=True)
        path.write_text(json.dumps(reply), encoding="utf-8-sig")
        data = read_feedback(path)
        self.assertEqual(len(checked_feedback(self.audit, data).notes), 11)
        for value in ({**data, "override": True}, {**data, "audit_id": "other"}, {"notes": []}):
            with self.assertRaises(ValueError):
                checked_feedback(self.audit, value)
        path.write_text('{"model":"a","model":"b"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重复"):
            read_feedback(path)

    def test_find_remeasures_rejects_stale_and_incomplete_and_supports_roundtrip(self):
        from drawing.mcp.workspace import FOLDER
        from drawing.millwork.find_reviews import FEEDBACK, find_reviews
        from drawing.millwork.workflow import stage

        with patch("drawing.millwork.assistant.complete", side_effect=answers):
            raw = request_review(self.cfg, self.audit, consent=True)
        workspace = review_workspace(self.input, self.output)

        def write(folder, data):
            with stage(folder, "成品复核") as (temp, dest):
                (temp / FEEDBACK).write_text(json.dumps(data), encoding="utf-8")
            return dest

        for bad in ({"notes": []}, {**raw, "audit_id": "old"}, {**raw, "notes": raw["notes"][1:]}):
            write(self.output, bad)
        write(self.root / "其他项目", raw)
        (workspace / FEEDBACK).write_text(json.dumps(raw), encoding="utf-8")
        with patch("drawing.millwork.find_reviews.inspect_pair", return_value=self.audit) as measure:
            self.assertEqual(find_reviews(self.input, self.output, workspace), (self.audit, ()))
            measure.assert_called_once_with(*self.files)
            place = write(workspace / FOLDER, raw)
            audit, matches = find_reviews(self.input, self.output)
            self.assertEqual(len(matches), 1)
            entry = matches[0]
            self.assertEqual(entry.path, place / FEEDBACK)
            self.assertIn(self.cfg.model, entry.label)
            # 桌面再次测量必须能回用刚预览的同一批意见。
            with patch("drawing.millwork.workflow.inspect_pair", return_value=audit):
                job = review_pair(
                    *self.files, self.output, review=entry.review.payload(), include_project=True
                )
                self.assertEqual(job.verification["结论冲突"], 1)
            write(self.input.parent, {**raw, "model": "另一批"})
            _, found = find_reviews(self.input, self.output, workspace)
            self.assertCountEqual([i.review.model for i in found], [self.cfg.model, "另一批"])
            self.audit.dwg_id = "f" * 64
            self.assertEqual(find_reviews(self.input, self.output)[1], ())

    def test_find_does_not_read_foreign_files_or_start_cad_without_results(self):
        from drawing.millwork.find_reviews import FEEDBACK, find_reviews

        for name in ["临时拷贝", "成品复核_其他客户", "分批复核_20261225_212222_abcddcba"]:
            target = self.output / name
            target.mkdir(parents=True)
            (target / FEEDBACK).write_text("{}", encoding="utf-8")
        with patch("drawing.millwork.find_reviews.inspect_pair") as measure:
            self.assertEqual(find_reviews(self.input, self.output), (None, ()))
            measure.assert_not_called()

    def test_copies_only_the_two_drawings(self):
        (self.input / "客户资料.txt").write_text("示例", encoding="utf-8")
        first = review_workspace(self.input, self.output)
        self.assertCountEqual([p.name for p in first.iterdir()], [DRAWING_DWG, DRAWING_DXF])
        self.files[0].write_text("版次二", encoding="utf-8")
        second = review_workspace(self.input, self.output)
        self.assertNotEqual(first, second)
        self.assertNotEqual((first / DRAWING_DXF).read_bytes(), (second / DRAWING_DXF).read_bytes())
        self.files[1].unlink()
        with self.assertRaises(ValueError):
            review_workspace(self.input, self.output)
        self.assertCountEqual(self.output.iterdir(), (first, second))
