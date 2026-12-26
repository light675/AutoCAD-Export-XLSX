# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""沟通整理按原话中的对象、尺寸轴和单位核实。"""

import unittest

from drawing.millwork.interview import SAMPLE, checked_notes, local_notes, validate
from drawing.millwork.plan import plan_house


def suggestion(key, value, row=1, line=1, section="cabinets"):
    return dict(section=section, row=row, field=key, value=value, line=line)


def model(text, *candidates):
    return validate(text, {"items": list(candidates)}, source="AI")


class SpokenSizes(unittest.TestCase):
    def test_short_form_has_same_geometry_and_identity(self):
        short = (
            SAMPLE.replace("原板长 2800，原板宽 1220", "原板长宽 280×122厘米")
            .replace("宽 4.85米，净高 2600", "宽高 4.85m乘260cm")
            .replace("宽 4760，高 2350", "宽高 4760x2350")
            .replace("分格数 5", "平分5格")
            .replace("毛洞宽 960，毛洞高 2110", "毛洞宽高 96×211厘米")
            .replace("宽 1540，高 2350，总深 580", "高×深×宽 2.35×0.58×1.54米")
            .replace("竖隔板数 1，每格层板数 3，门扇数 4", "1 块竖隔板，每格3块层板，4扇柜门")
            .replace("宽 120，高 86", "高86宽120")
        )
        notes = local_notes(short)
        self.assertEqual((notes.unparsed, notes.rejected), ((), 0))
        self.assertEqual(notes.draft(), local_notes(SAMPLE).draft())
        self.assertEqual(plan_house(notes.draft()).count, 37)

    def test_small_model_drops_ids_but_provides_measurements(self):
        raw = "柜体 C01，墙号 W01，宽高深 1.55×2.36×0.58米，4扇柜门，每格3块层板，板厚18，背板厚9，材质 暖白哑光"
        values = dict(
            width="1.55",
            height="2.36",
            depth="0.58",
            thickness="18",
            back="9",
            dividers="2",
            shelves="3",
            doors="4",
            hinge="无",
            material="暖白哑光",
        )
        reply = {"items": [suggestion(k, v) for k, v in values.items()]}
        notes = checked_notes(raw, reply)
        self.assertEqual(notes.draft(), local_notes(raw).draft())
        self.assertEqual(notes.rejected, 2)
        self.assertEqual([f.field for f in notes.facts if f.source == "原文编号"], ["id", "wall"])
        self.assertEqual(len(reply["items"]), 10)
        for raw in ("柜体 C01，宽 1500；柜体 C02，宽 1700", "柜体 C01，宽 1500\n柜体 C02，宽1700"):
            self.assertFalse(
                checked_notes(
                    raw,
                    {
                        "items": [
                            suggestion("width", "1500"),
                            suggestion("width", "1700", line=2 if "\n" in raw else 1),
                        ]
                    },
                ).facts
            )

    def test_multiple_codes_on_one_line(self):
        raw = "玄关柜C01，靠墙 W01，宽高深 1500*2350*580；书柜 C02，墙号 W02，高宽深 2.4m×1.2m×35cm"
        draft = local_notes(raw).draft()["cabinets"]
        self.assertEqual(
            draft,
            [
                dict(id="C01", wall="W01", width=1500, height=2350, depth=580),
                dict(id="C02", wall="W02", width=1200, height=2400, depth=350),
            ],
        )
        answer = model(
            raw,
            suggestion("width", "1.2", 2),
            suggestion("height", "2.4", 2),
            suggestion("width", "1200", 1),
            suggestion("id", "C02", 2),
            suggestion("id", "C01", 1),
            suggestion("wall", "W01", 2),
            suggestion("depth", "580", 1),
            suggestion("width", "2.4", 2),
        )
        self.assertEqual(answer.rejected, 3)
        self.assertEqual(
            answer.draft()["cabinets"], [dict(id="C01", depth=580), dict(id="C02", width=1200, height=2400)]
        )
        self.assertTrue(any("C02" in gap and "总深" in gap for gap in answer.unparsed))
        self.assertTrue(all(f.line == 1 and f.quote == raw for f in answer.facts))

    def test_shared_unit_is_bound_to_the_axis(self):
        raw = "衣柜，宽高深1.5×2.35×0.58 米"
        notes = model(
            raw, suggestion("width", "1.5"), suggestion("depth", "0.58"), suggestion("height", "1.5")
        )
        self.assertEqual(notes.draft()["cabinets"], [dict(width=1500, depth=580)])
        self.assertEqual(notes.rejected, 1)
        self.assertEqual(len(notes.unparsed), 1)
        self.assertIn("2.35米", notes.unparsed[0])

    def test_never_infer_order_or_truncate_units(self):
        for text, partial in [
            ("柜体 1500×2400×580", "1500"),
            ("柜体 宽高深 1500×2400", "1500"),
            ("门套 毛洞高高 900×2100", "900"),
            ("柜体 宽高深1.5米×2100×58厘米", "1.5"),
            ("柜体 宽1.5高2.4深0.58米", "1.5"),
            ("柜体 宽1米8", "1"),
            ("柜体 宽1米8", "8"),
            ("柜体 宽3,200", "200"),
            ("柜体 宽1 500高2300深580", "1500"),
            ("柜体 宽高 1.2x2.1英尺", "1.2"),
        ]:
            with self.subTest(text=text, partial=partial):
                note = model(
                    text, suggestion("width", partial, section="casings" if "门套" in text else "cabinets")
                )
                self.assertEqual(note.rejected, 1)
                self.assertFalse(local_notes(text).facts)

    def test_reject_crossed_rows_ids_and_unrelated_words(self):
        source = "柜体 C01，墙号 W01，左距 600，宽 1320\n柜体 C02，墙号 W02，宽 1690"
        for invalid in [
            suggestion("id", "W01"),
            suggestion("wall", "C01"),
            suggestion("hinge", "左"),
            suggestion("width", "1690", 1, 2),
            suggestion("width", "1320", 1, 1, "cladding"),
            suggestion("width", "1320", 2, 1),
        ]:
            with self.subTest(invalid=invalid):
                note = model(source, suggestion("id", "C01"), suggestion("id", "C02", 2, 2), invalid)
                self.assertEqual(note.rejected, 1)
        for duplicate in [suggestion("id", "C01", 2), suggestion("id", "C02", 1, 2)]:
            self.assertFalse(
                model(source, duplicate, suggestion("width", "1320"), suggestion("id", "C01")).facts
            )
        missing = model(source, suggestion("width", "1320"))
        self.assertFalse(missing.facts)
        self.assertEqual(len(missing.unparsed), 2)

    def test_choices_and_caution_stay_with_their_own_object(self):
        notes = local_notes("衣柜 C01，宽 1450 左右；柜体 C02，宽 1500，首扇合页 右")
        self.assertEqual(notes.draft()["cabinets"], [dict(id="C02", width=1500, hinge="右")])
        bad = model(
            "门套 T01，毛洞宽900；衣柜 C01，墙号 W01，宽 1400",
            suggestion("id", "C01"),
            suggestion("width", "900"),
        )
        self.assertEqual(bad.rejected, 1)
