# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""沟通资料、模型响应与表单的边界。无外部连接。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from drawing.ai_transport import Config, ProviderError
from drawing.millwork.form import load_form, save_form
from drawing.millwork.interview import SAMPLE, local_notes, request_notes, validate
from drawing.millwork.plan import plan_house


def candidate(field, value, *, line=1, row=1, section="cabinets"):
    return dict(section=section, field=field, value=value, row=row, line=line)


class Intake(unittest.TestCase):
    def test_all_uncertain_object_is_reported_without_promoting_any_field(self):
        raw = SAMPLE.replace("宽 1540", "宽大概 1540 左右")
        notes = local_notes(raw + "\n鞋柜 c01，宽未确认")
        partial = notes.draft()
        self.assertTrue(plan_house(partial).brief.ready)
        self.assertEqual(partial["cabinets"], [])
        self.assertEqual(notes.omissions(partial), ["第 5 行的柜体 C01"])
        self.assertEqual(notes.omissions(local_notes(SAMPLE).draft()), [])
        self.assertFalse(local_notes(SAMPLE).omissions(local_notes(SAMPLE).draft()))

    def test_scope_tracks_omitted_model_objects_and_section_not_just_code(self):
        notes = validate(
            "柜体 C08，宽 1800；门套 T02，毛洞宽 820\n插座 K01，底高 80",
            {"items": [candidate("id", "C08")]},
            source="AI",
        )
        data = notes.draft()
        data["cabinets"].append({"id": "T02"})
        excluded = notes.omissions(data)
        self.assertEqual(len(excluded), 2)
        self.assertIn("T02", excluded[0])
        self.assertIn("K01", excluded[1])

    def test_full_offline_round_trip(self):
        notes = local_notes(SAMPLE)
        self.assertFalse(notes.rejected or notes.unparsed)
        self.assertEqual(len(notes.facts), 60)
        plan = plan_house(notes.draft())
        self.assertTrue(plan.brief.ready)
        self.assertEqual(plan.count, 37)
        self.assertEqual(plan.walls["W01"]["width"], 4850)
        self.assertEqual(len(plan.units), 3)
        with tempfile.TemporaryDirectory() as root:
            path = save_form(notes.draft(), Path(root) / "沟通整理.docx")
            self.assertEqual(plan_house(load_form(path)).brief.digest, plan.brief.digest)

    def test_no_guesses_unrecognized_text_or_competing_dimensions(self):
        data = local_notes(
            "客户希望调整柜子\n衣柜 C01，宽 1800，高 2350，硬件另议\n柜体 C01，宽 1680，总深 60厘米"
        )
        self.assertEqual(len(data.unparsed), 2)
        self.assertEqual(data.draft()["cabinets"], [dict(id="C01", height=2350, depth=600)])
        with self.assertRaisesRegex(ValueError, "多个值"):
            data.draft(set(range(len(data.facts))))
        chosen = {i for i, c in enumerate(data.facts) if c.value != 1800}
        self.assertEqual(data.draft(chosen)["cabinets"][0]["width"], 1680)
        self.assertFalse(plan_house(data.draft(chosen)).brief.ready)

    def test_measurement_retains_user_confirmation(self):
        notes = local_notes("项目名称 样例，尺寸依据 复尺，复尺人 示例")
        self.assertNotIn("measurement", notes.draft()["project"])
        self.assertEqual(notes.draft({0, 1, 2})["project"]["measurement"], "复尺")
        maybe = local_notes("柜体 C08，宽 1500，高 2150，材质 待定")
        self.assertEqual(maybe.draft()["cabinets"], [])
        self.assertTrue(all(row.caution for row in maybe.facts))
        for line in ("尺寸还未复尺", "请复尺", "复尺人出差"):
            self.assertEqual(
                validate(line, {"items": [candidate("measurement", "复尺", section="project")]}).rejected, 1
            )

    def test_rejects_invented_and_truncated_evidence(self):
        raw = "书柜总深1580毫米，宽1.8米，首扇铰链左。"
        items = [
            candidate("depth", "580"),
            candidate("depth", "1580cm"),
            candidate("width", "1800"),
            candidate("width", "1"),
            candidate("height", "3000"),
            candidate("hinge", "右"),
            candidate("hinge", "左", line=2),
            candidate("hinge", "左", row=False),
            candidate("hinge", "左", row=81),
            candidate("free", "左"),
            {**candidate("width", "1.8米"), "script": "绘图"},
            candidate("height", True),
        ]
        result = validate(raw, {"items": items})
        self.assertEqual(result.rejected, len(items))
        self.assertEqual(result.facts, ())
        for raw in ("宽3米，另留3毫米", "宽3英寸", "高3平方", "高3cm²", "高3,200", "宽-3"):
            self.assertEqual(validate(raw, {"items": [candidate("width", "3")]}).rejected, 1, raw)

    def test_local_service_limitation_unit_lost_and_wrong_line(self):
        raw = "鞋柜宽 1.2米，高 800毫米，深 38厘米。\n书柜宽 1800毫米"
        data = {
            "items": [
                candidate("width", "1.2"),
                candidate("depth", "38"),
                candidate("height", "800毫米"),
                candidate("width", "1800"),
            ]
        }
        c = Config("http://127.0.0.1:8080/v1", "fictional")
        with patch("drawing.millwork.interview.complete", return_value=data) as call:
            for value in (False, "yes", 1):
                with self.assertRaises(ProviderError):
                    request_notes(c, raw, consent=value)
            call.assert_not_called()
            n = request_notes(c, raw, consent=True)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(
                call.call_args.args[2], "1. 鞋柜宽 1.2米，高 800毫米，深 38厘米。\n2. 书柜宽 1800毫米"
            )
            self.assertEqual(n.draft()["cabinets"], [{"width": 1200, "height": 800, "depth": 380}])
            self.assertEqual(n.rejected, 1)
            self.assertTrue(all(f.source == "AI" for f in n.facts))

            self.assertEqual(len(n.unparsed), 1)
            self.assertIn("第 2 行", n.unparsed[0])

    def test_swapped_and_omitted_dimensions(self):
        data = {
            "items": [
                candidate("height", "1800"),
                candidate("width", "2200"),
                candidate("door", "1"),
                candidate("depth", "580"),
                candidate("thickness", "9"),
            ]
        }
        notes = validate("柜体宽 1800，高 2200，总深 580，背板厚9", data, source="AI")
        self.assertEqual(notes.rejected, 4)
        self.assertEqual(notes.draft()["cabinets"], [{"depth": 580}])
        self.assertEqual(len(notes.unparsed), 3)
        self.assertTrue(any("背板厚" in gap for gap in notes.unparsed))
        notes = local_notes("柜体 C01，宽1800\n柜体 C01，宽1800左右")
        self.assertNotIn("width", str(notes.draft()))

    def test_duplicate_json_does_not_replace_confirmed_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "需求.json"
            path.write_text('{"project":{"title":"初稿","title":"覆盖"}}', encoding="utf-8-sig")
            with self.assertRaisesRegex(ValueError, "重复"):
                load_form(path)

    def test_input_limits(self):
        for raw in ("", "a" * 1201, "a" * 12001, "\n".join(["柜体"] * 201), "柜体\x00 10"):
            with self.assertRaises(ValueError):
                local_notes(raw)
        for payload in ([], {}, {"items": "x"}, {"items": [None] * 601}, {"items": [], "other": []}):
            with self.assertRaises(ProviderError):
                validate("无", payload)
