# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""试画后的补充沟通只改动明确采纳的字段。"""

import unittest

from drawing.api import propose_changes
from drawing.millwork.fields import example
from drawing.millwork.interview import local_notes
from drawing.millwork.plan import plan_house


class Amendments(unittest.TestCase):
    def test_mention_only_one_attribute(self):
        original = example()
        notes = local_notes("柜体 C01，宽改为 1.5米")
        self.assertTrue(all(f.caution for f in notes.facts))
        patch = notes.draft({0, 1})
        proposal = propose_changes(original, patch)
        self.assertEqual(len(proposal.changes), 1)
        row = proposal.summary()[0]
        self.assertEqual(
            (row["code"], row["field"], row["before"], row["after"], row["action"]),
            ("C01", "width", 1540, 1500, "改写"),
        )
        self.assertEqual(proposal.apply([]), original)
        amended = proposal.apply([0])
        expected = example()
        expected["cabinets"][0]["width"] = 1500
        self.assertEqual(amended, expected)
        self.assertEqual(original, example())
        self.assertTrue(plan_house(amended).brief.ready)
        self.assertNotEqual(plan_house(amended).brief.digest, plan_house(original).brief.digest)

    def test_no_deletes_or_implicit_unit_changes(self):
        same = propose_changes(
            example(), {"project": {"customer": ""}, "cabinets": [{"id": "c01", "width": "154 cm"}]}
        )
        self.assertFalse(same.changes)
        self.assertEqual(same.apply([]), example())

    def test_support_partial_drafts_new_objects_and_selective_fill(self):
        proposed = propose_changes(
            example(),
            {
                "project": {"surveyor": "示例人员", "revision": "B03"},
                "walls": [{"id": "w03", "width": "4000", "room": "厨房"}],
                "cabinets": [{"id": "C02", "height": "1800"}],
            },
        )
        actual = proposed.apply(
            [i for i, c in enumerate(proposed.changes) if c.action != "改写" and c.field != "width"]
        )
        self.assertEqual(actual["project"]["surveyor"], "示例人员")
        self.assertEqual(actual["project"]["revision"], example()["project"]["revision"])
        self.assertEqual(actual["walls"][-1], {"id": "W03", "room": "厨房"})
        self.assertFalse(plan_house(actual).brief.ready)
        self.assertEqual(actual["cabinets"], example()["cabinets"])
        self.assertEqual(proposed.apply([]), example())

    def test_unknown_or_conflicting_keys_cannot_change_multiple_records(self):
        for change in (
            {"walls": [{"id": "C01", "width": 100}]},
            {"cabinets": [{"width": 1800}]},
            {"walls": [{"id": "W01"}, {"id": "w01", "room": "厨房"}]},
            {"obstacles": [{"id": "K01", "width": -10}]},
            {"cabinets": [{"id": "C01", "remove": True}]},
            {"unknown": []},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                propose_changes(example(), change)
        proposal = propose_changes(example(), {"walls": [{"id": "W03"}]})
        for rows in (True, [False], [-1], [1], None, ["0"]):
            with self.assertRaises(ValueError):
                proposal.apply(rows)
        self.assertEqual(proposal.apply([0])["walls"][-1], {"id": "W03"})
