# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""二维板件试拼的证据边界。尺寸不拉伸，图框不串，确认前不写入模型。"""

from __future__ import annotations

import base64
import random
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from openpyxl import load_workbook

from drawing import examples
from drawing.api import analyze, export_document, trial_assembly
from drawing.api.protocol import dispatch
from drawing.cabinet.checks import check_assembly
from drawing.cabinet.cuts import Case, cases
from drawing.cabinet.tryfit import JOINTS, fit, recommend
from quote_data import prepare_lines


def board(name, a, b, t=18, n=1, *, frame="Z01", code="CAB-01", client="甲"):
    return {
        "图框ID": frame,
        "部件编号": code,
        "部件名称": name,
        "长(mm)": a,
        "宽(mm)": b,
        "厚(mm)": t,
        "数量": n,
        "客户姓名": client,
    }


def frame():
    return [board("左右侧板", 1800, 500, n=2), board("顶板", 764, 480), board("底板", 764, 500)]


class CutTrials(unittest.TestCase):
    def test_required_sides_and_unique_frame(self):
        self.assertEqual(len(cases(prepare_lines(frame()))), 1)
        for rows in (
            frame()[1:],
            frame() * 2,
            frame() + [board("侧板", 620, 480)],
            [board("左侧板", 1800, 500, n=2), *frame()[1:]],
        ):
            self.assertFalse(cases(prepare_lines(rows)))
        for edit in (
            {"客户姓名": "乙"},
            {"下单日期": "2027-01-01"},
            {"布局": "Layout2"},
            {"图框ID": "Z02"},
            {"数量": 0},
            {"厚(mm)": "-1"},
            {"处理": "排除"},
            {"部件名称": "抽屉顶板"},
            {"部件名称": "弧形顶板"},
            {"数量": 12000},
        ):
            rows = frame()
            rows[1].update(edit)
            with self.subTest(edit=edit):
                self.assertFalse(cases(prepare_lines(rows)))
        self.assertEqual(len(cases(prepare_lines(frame() + [dict(row, 图框ID="ZZ") for row in frame()]))), 2)

    def test_mixed_codes_only_in_a_unique_explicit_frame(self):
        rows = [dict(line, 部件编号=f"C{n}") for n, line in enumerate(frame())]
        [item] = cases(prepare_lines(rows))
        self.assertTrue(item.note)
        self.assertTrue(fit(item).warnings)
        self.assertFalse(cases(prepare_lines([dict(line, 图框ID="") for line in rows])))
        self.assertFalse(cases(prepare_lines(rows + rows)))

    def test_paired_top_and_bottom_and_pending_exclusions(self):
        rows = [
            board("左右侧板", 1800, 500, n=2),
            board("上下板", 764, 500, n=2),
            board("抽屉底板", 390, 430),
            board("铰链", 52, 18, t=3),
            board("门板", 1796, 398, n=2),
        ]
        rows[0]["版本状态"] = "版本冲突"
        [item] = cases(prepare_lines(rows))
        self.assertEqual(item, Case.restore(asdict(item)))
        trial = fit(item)
        self.assertTrue(trial.assembly.inferred)
        self.assertTrue(item.pending)
        self.assertEqual(len(trial.assembly.panels), 4)
        self.assertEqual(len({p.code for p in trial.assembly.panels}), 4)
        self.assertEqual(len(trial.omitted), 3)

    def test_assembly_styles_and_layout(self):
        for mode in JOINTS:
            over_top = mode in ("top", "both")
            over_bottom = mode in ("bottom", "both")
            rows = frame()
            rows[1]["长(mm)"] += 36 * over_top
            rows[2]["长(mm)"] += 36 * over_bottom
            [item] = cases(prepare_lines(rows))
            if mode != "both":
                self.assertEqual(recommend(item), mode)
            assembled = fit(item, mode)
            self.assertEqual(assembled.dimensions, (800, 500, 1800 + 18 * (over_top + over_bottom)))
            self.assertEqual(assembled.width_gap, 0)
            self.assertFalse(check_assembly(assembled.assembly).findings)
            top = next(p for p in assembled.assembly.panels if p.kind == "top")
            self.assertEqual(top.bounds.low[1], 20)
            rev = fit(item, mode, rear=False)
            self.assertEqual(next(p for p in rev.assembly.panels if p.kind == "top").bounds.low[1], 0)
        with self.assertRaises(ValueError):
            fit(item, "wrong")

    def test_gap_without_clash_and_interference(self):
        for length, expected in ((752, "框架未接合"), (790, "板件干涉")):
            rows = frame()
            rows[1]["长(mm)"] = length
            [item] = cases(prepare_lines(rows))
            trial = fit(item)
            self.assertEqual(trial.width_gap, abs(length - 764))
            check = check_assembly(trial.assembly)
            self.assertIn(expected, {f.rule for f in check.findings})
            self.assertEqual(next(p for p in trial.assembly.panels if p.kind == "top").size[0], length)

    def test_shelves_dividers_and_unsupported_components(self):
        rows = frame() + [
            board("中竖板", 1764, 495),
            board("活动层板", 373, 470, n=4),
            board("背板", 1800, 800, t=9),
        ]
        [item] = cases(prepare_lines(rows))
        trial = fit(item)
        self.assertEqual(len(trial.assembly.panels), 10)
        self.assertEqual(trial.dimensions, (800, 509, 1800))
        self.assertTrue(any("等分" in n for n in trial.assembly.notes))
        self.assertFalse(check_assembly(trial.assembly).findings)
        [item] = cases(prepare_lines(rows + [board("第二块背板", 800, 900, t=9)]))
        self.assertEqual(len(fit(item).omitted), 2)
        rows[-2]["数量"] = 3
        [item] = cases(prepare_lines(rows))
        self.assertEqual(len(fit(item).omitted), 1)
        self.assertNotIn("shelf", {p.kind for p in fit(item).assembly.panels})

    def test_random_length_direction_preserves_each_input(self):
        rng = random.Random(1047)
        for _ in range(150):
            w, d, h, t = (
                rng.randint(620, 1350),
                rng.randint(300, 590),
                rng.randint(1400, 2600),
                rng.choice([12, 16, 18, 22]),
            )
            rows = []
            for name, a, b in (
                ("左侧板", h, d),
                ("右侧板", h, d),
                ("顶板", w - t * 2, d),
                ("底板", w - t * 2, d),
                ("搁板", w - t * 2, d - 12),
            ):
                if rng.choice((False, True)):
                    a, b = b, a
                rows.append(board(name, a, b, t=t))
            rng.shuffle(rows)
            lines = prepare_lines(rows)
            [case] = cases(lines)
            trial = fit(case)
            self.assertEqual(trial.dimensions, (w, d, h))
            for p in trial.assembly.panels:
                row = int(p.code.split("-")[0][1:])
                self.assertEqual(sorted(p.size), sorted(lines[row - 10].size))


class TrialDataTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = examples.create_examples(self.root, "trial") / examples.TRIAL

    def test_summary_and_api_consent(self):
        data = analyze(self.path)
        self.assertEqual(len(data["trial_candidates"]), 2)
        trial = data["trial_candidates"][1]
        self.assertEqual(trial["summary"]["净宽差(mm)"], 24)
        book = export_document(self.path, self.root)
        self.assertEqual(len(book.fit_cases), 2)
        self.assertEqual(book.counts["included"], 10)
        self.assertEqual(book.counts["spatial"], 0)
        wb = load_workbook(Path(book.folder) / book.workbook)
        self.assertEqual(wb["二维切料试拼"]["F6"].value, 24)
        self.assertEqual(wb["二维切料试拼"]["F6"].data_type, "n")
        wb.close()
        req = {
            "file": {"filename": self.path.name, "data": base64.b64encode(self.path.read_bytes()).decode()},
            "trial": {"id": trial["id"], "confirmed": True},
            "include_model": True,
            "include_excel": True,
        }
        resp = dispatch("/v1/cabinets/check", req, self.root)
        self.assertTrue(resp["inferred"])
        self.assertEqual(resp["panels"], 8)
        self.assertEqual({f["rule"] for f in resp["findings"]}, {"板件干涉", "超出外廓"})
        for bad in ({"confirmed": False}, {"confirmed": 1}, {"joint": "free"}, {"rear": 1}):
            with self.assertRaises(ValueError):
                dispatch("/v1/cabinets/check", dict(req, trial={**req["trial"], **bad}), self.root)
        self.assertEqual(len(trial_assembly(self.path, trial["id"]).panels), 8)
        self.path.write_bytes(self.path.read_bytes() + b"\r\n")
        with self.assertRaisesRegex(ValueError, "重新解析"):
            trial_assembly(self.path, trial["id"])
