# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""补充需求时只提问缺少的内容，回填不能动其他对象。"""

import unittest
from copy import deepcopy

from drawing.millwork.amendments import propose_changes
from drawing.millwork.fields import example
from drawing.millwork.interview import local_notes
from drawing.millwork.plan import plan_house
from drawing.millwork.questions import checklist, questions


class MissingFields(unittest.TestCase):
    def test_asks_only_missing_not_customer_or_completed_work(self):
        payload = example()
        payload["project"].update(customer="客户占位", company="单位占位")
        del payload["cabinets"][0]["height"]
        del payload["cabinets"][0]["hinge"]
        del payload["walls"][0]["clear_depth"]
        prompts = questions(plan_house(payload).brief, payload)
        self.assertEqual(len(prompts), 2)
        text = checklist(prompts)
        for s in ("客户占位", "单位占位", "C02", "门扇数", "墙面位置"):
            self.assertNotIn(s, text)
        self.assertIn("前方净空（mm）", text)
        self.assertIn("左 / 右 / 无", text)
        answers = "\n".join(q.reply for q in prompts)
        empty = local_notes(answers)
        self.assertFalse(propose_changes(payload, empty.draft()).changes)
        filled = (
            answers.replace("高度 待填写", "高度 2350")
            .replace("首扇铰链 待填写", "首扇铰链 左")
            .replace("前方净空 待填写", "前方净空 2.9米")
        )
        notes = local_notes(filled)
        self.assertFalse(notes.rejected or notes.unparsed)
        updated = propose_changes(payload, notes.draft())
        self.assertEqual(len(updated.changes), 3)
        self.assertEqual(updated.apply([]), payload)
        final = updated.apply([0, 1, 2])
        self.assertTrue(plan_house(final).brief.ready)
        self.assertEqual(final["walls"][0]["clear_depth"], 2900)
        self.assertEqual(payload["cabinets"][1], final["cabinets"][1])

    def test_empty_rows_dont_shift_ids(self):
        payload = example()
        for row in payload["cabinets"]:
            del row["width"]
        payload["cabinets"].insert(0, {})
        prompts = questions(plan_house(payload).brief, payload)
        self.assertEqual([p.target for p in prompts], ["柜体 C01", "柜体 C02"])
        del payload["cabinets"][1]["id"]
        p = questions(plan_house(payload).brief, payload)[0]
        self.assertEqual(p.reply, "")
        self.assertIn("填好编号", p.ask)

    def test_empty_document_does_not_assume_a_component(self):
        p = questions(plan_house({}).brief, {})
        self.assertTrue(any("木作范围" == r.target and not r.reply for r in p))
        original = deepcopy(p)
        self.assertTrue(any(r.target == "墙面定位" and "墙号 待填写" in r.reply for r in p))
        self.assertFalse(local_notes("\n".join(q.reply for q in p)).facts)
        self.assertEqual(p, original)
