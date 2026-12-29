# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""对话摘录、任务权限、异常和项目规范的独立回归样例。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

from drawing import api
from drawing.ai_transport import ProviderError
from drawing.assistant.model import default_config
from drawing.assistant.session import Request, run_design
from drawing.mcp.workspace import FOLDER, Workspace
from drawing.millwork import workflow
from drawing.sketch.operations import CREATE
from tests.test_design_knowledge import adopt, style
from tests.test_design_session import CONFIG, NOTES, response
from tests.test_design_sources import TEXT, _Fixture


def quoted(line=1, doors="4", shelves="3"):
    return [
        dict(section="cabinets", row=1, field=k, value=v, line=line)
        for k, v in [("doors", doors), ("shelves", shelves), ("hinge", "左")]
    ]


class Extract(_Fixture, unittest.TestCase):
    def test_placeholders_keep_original_numbering(self):
        raw = "按图做\n四扇门，每格三层板，首扇铰链左\n用料按清单"
        data = self.preview(raw, items=quoted(2))
        self.assertTrue(data.plan.brief.ready, data.plan.brief.issues)
        self.assertEqual({e.location for e in data.evidence if e.source == "text"}, {"原话第 2 行"})
        self.assertFalse(self.preview(raw, items=quoted(1)).plan.brief.ready)

    def test_exact_spoken_counts_and_model_phrasing(self):
        expected = self.preview().plan.brief.digest
        for text, items in (
            ("四扇门，每格放三块层板，第一扇合页在左侧", quoted(1, "四", "三")),
            ("柜体 C01 柜门做 4 扇，每格层板做 3 块，首扇铰链在左", quoted()),
            ("按图做\n四扇门，每格三层板，首扇铰链左", quoted(2, "四", "三")),
        ):
            with self.subTest(text=text):
                data = self.preview(text, items=items)
                self.assertTrue(data.plan.brief.ready, data.plan.brief.issues)
                self.assertEqual(data.plan.brief.digest, expected)

    def test_extra_or_contradictory_words_still_block(self):
        raw = "柜体 C01 柜门做 4 扇，每格层板做 3 块，首扇铰链在左"
        for tail in ("，另外做抽屉", "，宽 1500", "，柜体 C02", "，材质 橡木", "，不要门", "，宽大约 1540"):
            with self.subTest(tail=tail):
                self.assertFalse(self.preview(raw + tail, items=quoted()).plan.brief.ready)
        for items in (quoted()[1:], quoted(1, "三", "四"), quoted(1, "5", "3")):
            self.assertFalse(self.preview(raw, items=items).plan.brief.ready)
        self.assertFalse(self.preview(TEXT, items=quoted(1, "四", "三")).plan.brief.ready)

    def test_illegal_followup_numbers_remain_in_questions(self):
        for phrase, extra in (
            ("柜门做 4.5 扇", []),
            ("宽 1540，宽做 0 mm", [dict(quoted()[0], field="width", value="1540")]),
        ):
            with self.subTest(phrase=phrase):
                raw = f"柜体 C01，门扇数 4，{phrase}，每格层板做 3 块，首扇铰链在左"
                data = self.preview(raw, items=quoted() + extra)
                self.assertFalse(data.plan.brief.ready)
                self.assertIn(phrase.split("，")[-1], str(data.plan.brief.issues))


class Permissions(_Fixture, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.prepare()
        self.work = Workspace(self.root, True, False, True)
        self.out = self.root / FOLDER

    def rectangle(self):
        doc = ezdxf.new("R2018", units=4)
        doc.modelspace().add_lwpolyline([(0, 0), (50, 0), (50, 20), (0, 20)], close=True)
        doc.saveas(self.ref)
        self.original = self.ref.read_bytes()

    def test_complete_cannot_request_create_or_switch_to_design(self):
        self.rectangle()
        call = response("draw_sketch", {"operations": [{"op": "circle", "center": [10, 10], "radius": 3}]})
        req = Request("请补标", self.ref.name, mode="complete")
        with patch("drawing.assistant.model.post_json", return_value=call) as post:
            with self.assertRaises(ProviderError):
                run_design(self.work, req, config=CONFIG, consent=True)
        self.assertEqual(
            {t["function"]["name"] for t in post.call_args_list[0].args[1]["tools"]},
            {"ask_user", "complete_drawing"},
        )
        with self.assertRaisesRegex(ValueError, "补全"):
            run_design(self.work, Request(TEXT, self.ref.name, self.bom.name, mode="complete"))
        self.assertFalse(self.out.exists())
        self.assertEqual(self.ref.read_bytes(), self.original)

    def test_add_to_existing_keeps_previous_unlabelled_rectangle(self):
        self.rectangle()
        call = response("draw_sketch", {"operations": [{"op": "circle", "center": [10, 10], "radius": 3}]})
        with patch(
            "drawing.assistant.model.post_json", side_effect=[call, response("record_review", NOTES)]
        ) as post:
            result = run_design(self.work, Request("加圆", self.ref.name), config=CONFIG, consent=True)
        body = post.call_args_list[0].args[1]
        tools = {t["function"]["name"]: t["function"]["parameters"] for t in body["tools"]}
        ops = tools["draw_sketch"]["properties"]["operations"]["items"]["properties"]["op"]["enum"]
        self.assertEqual(set(ops), set(CREATE))
        self.assertNotIn("delete", str(body["messages"]))
        self.assertNotIn("complete_drawing", result["events"])
        self.assertEqual(result["review"]["dimensions"], 0)
        self.assertEqual([p.name for p in self.out.iterdir()], [result["job"]["folder"]])
        self.assertEqual(self.ref.read_bytes(), self.original)

    def test_offline_unknown_addition_never_changes_existing_dimensions(self):
        self.rectangle()
        result = run_design(self.work, Request("右边再加一组同款抽屉", self.ref.name))
        self.assertEqual(result["phase"], "待补充")
        self.assertFalse(self.out.exists())

    def test_error_after_output_keeps_path_private_and_copy_accessible(self):
        call = response("draw_sketch", {"operations": [{"op": "circle", "center": [2, 5], "radius": 3}]})
        with patch("drawing.assistant.model.post_json", side_effect=[call, TimeoutError(str(self.root))]):
            result = run_design(self.work, Request("画圆"), config=CONFIG, consent=True)
        self.assertEqual(result["phase"], "待复核")
        self.assertNotIn(str(self.root), result["message"])
        self.assertTrue((self.out / result["job"]["folder"]).is_dir())

    def test_model_and_mcp_preserve_chinese_quotes(self):
        raw = "按图做\n四扇门，每格三层板，首扇铰链左"
        answers = [
            response("preview_design_sources", {"items": quoted(2, "四", "三"), "appearance": ""}),
            response("draw_design_sample", {}),
            response("record_review", NOTES),
        ]
        with patch("drawing.assistant.model.post_json", side_effect=answers) as post:
            result = run_design(
                self.work, Request(raw, self.ref.name, self.bom.name), config=CONFIG, consent=True
            )
        sent = json.loads(post.call_args_list[0].args[1]["messages"][-1]["content"])
        self.assertIn("2. 四扇门", sent["lines"])
        self.assertEqual(result["phase"], "待确认", result.get("questions"))
        self.assertTrue(result["sample"]["verification"]["matches"])

    def test_standards_are_independent_of_personal_taste(self):
        group = self.work.outputs(create=True)
        book = adopt(api.Knowledge(), style())
        api.save_knowledge(group, book, api.Knowledge().revision)
        req = Request(TEXT, self.ref.name, self.bom.name, use_knowledge=False)
        self.assertEqual(run_design(self.work, req)["phase"], "待确认")
        old = book.revision
        book = adopt(book, api.Rule("规范", "cabinets", "thickness", 20, "工序", "厚度要求"))
        api.save_knowledge(group, book, old)
        result = run_design(self.work, req)
        self.assertIn("板厚", str(result.get("questions")))
        self.assertNotIn("draw_design_sample", result["events"])

    def test_new_standard_invalidates_old_no_preference_proof(self):
        req = Request(TEXT, self.ref.name, self.bom.name, use_knowledge=False)
        with patch.object(workflow.secrets, "randbelow", return_value=235539):
            result = run_design(self.work, req)
        book = adopt(api.Knowledge(), api.Rule("规范", "cabinets", "thickness", 20, "工序", "厚度要求"))
        api.save_knowledge(self.out, book, api.Knowledge().revision)
        with patch.object(workflow.native, "ready") as cad, self.assertRaisesRegex(ValueError, "知识|规范"):
            api.deliver(
                result["design"]["draft"],
                self.out,
                self.out / result["job"]["folder"],
                confirmed=True,
                reviewer="虚构测试",
                code="00235539",
                resolve_input=self.work.source,
            )
        cad.assert_not_called()

    def test_provider_specific_name_does_not_forward_to_custom_url(self):
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "fixture", "DEEPSEEK_MODEL": "test"}, clear=True):
            self.assertEqual(default_config().model, "test")
            with patch.dict("os.environ", {"CAD_EXPORT_AI_BASE_URL": "https://example.org"}):
                self.assertFalse(default_config().api_key)
