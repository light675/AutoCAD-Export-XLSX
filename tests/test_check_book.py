# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""核验表回看、实体对照与关联校验。所有示例均为人造数据。"""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np
from openpyxl import load_workbook

from drawing.cabinet.render import Camera, render
from drawing.millwork.books import Report
from drawing.millwork.evidence import Note, Review, audit_id
from drawing.millwork.inspection import Measure, Reading, compare
from drawing.millwork.paired_solids import compare_solids, panel
from drawing.millwork.results import read_checks
from drawing.millwork.solids import Model, Solid
from drawing.millwork.workflow import _job


def shelf(key, level):
    return Solid(key, "C01", "G0001", "shelf", "-", (0, 0, level), (700, 500, 18))


def record(*parts):
    groups = Model(list(parts))
    return Reading(
        [
            Measure(
                code,
                "门板" if items[0].role == "door" else "层板",
                *items[0].cut,
                len(items),
                tuple(s.handle for s in items),
            )
            for code, items in groups.groups().items()
        ],
        model=groups,
    )


class CheckBookTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.door = Solid("4", "C01", "G0002", "door", "left", (0, -275, 500), (746, 18, 980))
        self.before = record(shelf("1", 310), shelf("2", 610), shelf("3", 910), self.door)

    def save(self, after, review=False):
        audit = compare(self.before, after)
        audit.dxf_id = "a" * 64
        audit.dwg_id = "b" * 64
        opinion = (
            Review(
                audit_id(audit),
                "示例",
                (Note("G0001", "一致", "已核对三层板件"), Note("G0002", "需复核", "请核对门板方向")),
            )
            if review
            else None
        )
        return Report(audit, review=opinion).save(self.folder)[2]

    def test_keep_one_moved_piece_and_follow_between_pages(self):
        after = record(shelf("A", 910), shelf("B", 626), shelf("C", 310), replace(self.door, handle="D"))
        path = self.save(after)
        saved = _job(self.folder, "已重新测量", None)
        book = read_checks(path, saved.report_id)
        checks = list(book.sections["逐项核对"].select(pending=True))
        self.assertEqual([(c.code, c.source_row) for c in checks], [("G0001", 5)])
        rows = list(book.sections["DWG 三维"].select("层板", code="G0001", pending=True))
        self.assertEqual(len(rows), 3)
        self.assertEqual(len(list(book.sections["DXF 算法"].select(pending=True))), 2)
        pieces = compare_solids(book)
        self.assertEqual(len(pieces), 4)
        self.assertEqual(
            [(p.left.handle, p.right.handle, p.differences) for p in pieces if p.differences],
            [("2", "B", ("位置",))],
        )
        with path.open("ab") as f:
            f.write(b"changed")
        with self.assertRaisesRegex(ValueError, "已变化"):
            book.verify()
        with self.assertRaisesRegex(ValueError, "已被改动"):
            read_checks(path, saved.report_id)

    def test_one_missing_and_one_switched_not_every_shelf(self):
        after = record(shelf("A", 910), shelf("B", 310), replace(self.door, hinge="right"))
        parts = compare_solids(read_checks(self.save(after)))
        self.assertEqual(
            [(p.left.handle, p.differences) for p in parts if p.differences],
            [("2", ("DWG 缺件",)), ("4", ("铰链",))],
        )

    def test_ai_opinion_flags_corresponding_rows(self):
        checks = read_checks(self.save(self.before, review=True))
        for name in ("AI 复核", "逐项核对", "DXF 三维", "DWG 三维"):
            self.assertEqual([p.code for p in checks.sections[name].select(pending=True)], ["G0002"])
        self.assertEqual(next(checks.sections["AI 复核"].select("门板方向")).code, "G0002")

    def test_ignore_no_formulas_hidden_pages_or_invalid_solids(self):
        path = self.save(self.before)
        for i, (addr, value) in enumerate(
            [("G5", "=1+1"), ("E5", "nan"), ("D6", "1"), ("K6", "右"), ("B6", "?"), ("D5", None)]
        ):
            with self.subTest(addr=addr):
                out = self.folder / f"坏表{i}.xlsx"
                wb = load_workbook(path)
                if value is None:
                    wb["DWG 三维"].sheet_state = "hidden"
                else:
                    wb["DWG 三维"][addr] = value
                wb.save(out)
                wb.close()
                with self.assertRaises(ValueError):
                    compare_solids(read_checks(out))

    def test_common_camera_preserves_vertical_offset(self):
        a, b = panel(shelf("1", 310)), panel(shelf("2", 510))

        def row(piece, fit):
            pic = render([piece], 224, 224, camera=Camera(0, 0), grid=False, fit_panels=fit)
            return np.where(pic.ids >= 0)[0].mean()

        self.assertAlmostEqual(row(a, None), row(b, None))
        self.assertGreater(row(a, [a, b]) - row(b, [a, b]), 40)
