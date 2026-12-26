# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""练习数据也必须使用真实解析器与输出逻辑。"""

import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from drawing import examples
from drawing.cabinet.checks import check_assembly
from drawing.cabinet.exchange import read_model
from drawing.naming.save import write_names
from drawing.naming.suggest import plan_names


class ExampleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_never_replace_an_existing_sample(self):
        first = examples.create_examples(self.root, "names")
        table = first / examples.TARGET
        original = table.read_bytes()
        second = examples.create_examples(self.root, "names")
        self.assertNotEqual(first, second)
        self.assertEqual(original, table.read_bytes())
        with self.assertRaises(ValueError):
            examples.create_examples(self.root, "bad")

    def test_example_source_and_review_copy(self):
        folder = examples.create_examples(self.root, "names")
        plan = plan_names(folder / examples.TARGET, folder / examples.REFERENCE)
        self.assertEqual(len(plan.source.missing), 7)
        self.assertCountEqual(plan.alternatives["S1R7"], ["顶板", "底板"])
        good = {key: s.name for key, s in plan.suggestions.items() if s.reliable}
        self.assertEqual(len(good), 5)
        dest = write_names(plan.source, good, self.root / "补名.xlsx")
        book = load_workbook(dest)
        self.addCleanup(book.close)
        ws = book.active
        self.assertEqual(ws["C2"].value, "左侧板")
        self.assertFalse(ws["C7"].value)
        self.assertEqual(ws["C5"].value, "背板")
        self.assertEqual(ws["J2"].value, "=D2*E2*G2/1000000")
        self.assertEqual(ws.freeze_panes, "D2")

    def test_wood_and_correction_are_self_contained(self):
        from drawing.correction.plan import STYLE, create
        from drawing.millwork.form import load_form
        from drawing.millwork.interview import local_notes
        from drawing.millwork.plan import plan_house

        demo = examples.create_examples(self.root, "wood")
        self.assertCountEqual([f.name for f in demo.iterdir()], (examples.WOOD, examples.NOTES))
        plan = plan_house(load_form(demo / examples.WOOD))
        self.assertTrue(plan.brief.ready)
        self.assertEqual(plan.count, 57)
        draft = local_notes((demo / examples.NOTES).read_text(encoding="utf-8-sig"))
        self.assertTrue(plan_house(draft.draft()).brief.ready)
        folder = examples.create_examples(self.root, "correction")
        plan = create(folder / examples.CORRECTION)
        self.assertEqual(len([e for e in plan.edits if e.kind == STYLE]), 4)

    def test_two_deliberate_model_errors(self):
        root = examples.create_examples(self.root, "cabinet")
        good = read_model(root / examples.NORMAL)
        bad = read_model(root / examples.ERRORS)
        real = read_model(root / examples.SOLIDS)
        self.assertEqual([len(a.panels) for a in (good, bad, real)], [16, 16, 16])
        self.assertFalse(check_assembly(good).findings)
        problems = [f.rule for f in check_assembly(bad).findings]
        self.assertIn("开门干涉", problems)
        self.assertIn("板件干涉", problems)
        self.assertIn("疑似悬空", problems)
        imported = [f.rule for f in check_assembly(real).findings]
        self.assertEqual(problems.count("板件干涉"), imported.count("板件干涉"))
        self.assertNotIn("开门干涉", imported)
