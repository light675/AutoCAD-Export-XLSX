# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""验证知识追溯、版本控制、明确值优先、失效检查和局部试画。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

from drawing import api
from drawing.mcp.workspace import Workspace
from drawing.millwork import workflow
from drawing.millwork.fields import example
from drawing.millwork.knowledge import BOOK
from tests.test_design_sources import TEXT, _Fixture


def adopt(book, rule, *, replacing=""):
    book = book.propose(rule, replacing=replacing)
    row = book.history[-1]
    return book.decide(row.key, row.version, "审核员", accept=True)


def style(value="左", **scope):
    return api.Rule("偏好", "cabinets", "hinge", value, "展厅样柜", "首扇靠墙", **scope)


class Book(_Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.prepare()
        self.w = Workspace(self.root, True, False, True)
        self.out = self.w.outputs(create=True)

    def test_candidate_approval_replace_revoke_and_version(self):
        empty = api.load_knowledge(self.out)
        proposed = empty.propose(style())
        self.assertEqual(empty.digest, proposed.digest)
        self.assertNotEqual(empty.revision, proposed.revision)
        key = proposed.history[0].key
        approved = proposed.decide(key, 1, "验证", accept=True)
        api.save_knowledge(self.out, approved, empty.revision)
        self.assertEqual(api.load_knowledge(self.out), approved)
        with self.assertRaisesRegex(ValueError, "更新"):
            api.save_knowledge(self.out, proposed, empty.revision)
        replacement = adopt(approved, style("右"), replacing=key)
        self.assertEqual([r.value for r in replacement.active], ["右"])
        self.assertEqual(replacement.history[0].status, "已替换")
        self.assertFalse(replacement.decide(key, 2, "核查", accept=False).active)
        with self.assertRaises(ValueError):
            replacement.decide(key, 1, "核查", accept=True)
        (self.out / BOOK).write_text("not-json", "utf8")
        with self.assertRaises(ValueError):
            api.load_knowledge(self.out)

    def test_scoped_conflicts_constraints_and_explicit_priority(self):
        book = adopt(api.Knowledge(), style())
        book = adopt(book, style("右", room="餐厅"))
        book = adopt(book, style("右", room="玄关", material="暖白哑光"))
        short = "做4扇门，每格3层板"
        result = self.preview(short, knowledge=book)
        self.assertFalse(self.preview(short).plan.brief.ready)
        self.assertTrue(result.plan.brief.ready)
        self.assertEqual(result.plan.units[0].row["hinge"], "右")
        self.assertEqual(self.preview(TEXT, knowledge=book).plan.units[0].row["hinge"], "左")
        other = adopt(book, style(room="玄关", material="暖白哑光"))
        self.assertFalse(self.preview(short, knowledge=other).plan.brief.ready)
        self.assertFalse(self.preview(TEXT + "，宽 1500", knowledge=book).plan.brief.ready)
        for field in ("width", "height", "depth", "x", "thickness", "material"):
            with self.assertRaises(ValueError):
                book.propose(api.Rule("偏好", "cabinets", field, 99, "经验", "测试"))
        standard = api.Rule("规范", "cabinets", "thickness", 16, "样例工序", "板厚约束")
        result = self.preview(TEXT, knowledge=adopt(book, standard))
        self.assertFalse(result.plan.brief.ready)
        self.assertIn("板厚", str(result.plan.brief.issues))
        self.assertEqual(result.plan.brief.data["cabinets"][0]["thickness"], 18)

    def test_learn_only_approved_fields_and_keep_prior(self):
        data = example()
        proposed = list(api.learn_brief(data, "虚构样板", "用于验证"))
        self.assertTrue(proposed)
        self.assertNotIn("样例客户", str(proposed))
        data["cabinets"][0]["shelves"] = 5
        data["cabinets"][0]["height"] += 25
        changes = list(api.learn_brief(data, "虚构样板修改", "多放一层", before=example()))
        self.assertEqual(len(changes), 1)
        self.assertEqual((changes[0].field, changes[0].before, changes[0].value), ("shelves", 3, 5))
        self.assertFalse(api.Knowledge().propose(changes[0]).active)

    def test_separate_case_does_not_import_dimensions_or_identity(self):
        # 从既有样板提取经验，另建不同尺寸、不同编号的留出样本。
        from tests.test_design_sources import ROW, rectangle

        book = api.Knowledge()
        for suggestion in api.learn_brief(example(), "旧样板", "对照试验"):
            if suggestion.section == "cabinets":
                book = adopt(book, suggestion)
        self.assertTrue(book.active)
        doc = ezdxf.new("R2018", units=4)
        rectangle(doc, "墙面 F02", 0, 0, 3700, 2635)
        rectangle(doc, "柜体 N03", 310, 0, 1620, 2190)
        for note in (
            "项目名称 留出样本，需求版次 B03，尺寸依据 方案",
            "墙面 F02，房间 玄关，墙面位置 里墙，前方净空 2580",
            "柜体 N03，深 520",
        ):
            doc.modelspace().add_text(note)
        doc.saveas(self.ref)
        self.materials(ROW.replace("C01", "N03"))
        baseline = self.preview("按图做")
        result = self.preview("按图做", knowledge=book)
        self.assertEqual(sum(i.level == "缺项" for i in baseline.plan.brief.issues), 5)
        self.assertTrue(result.plan.brief.ready, result.plan.brief.issues)
        self.assertEqual(result.summary()["applied_count"], 5)
        row = result.plan.units[0].row
        self.assertEqual(
            [row[k] for k in ("id", "width", "height", "depth", "x")], ["N03", 1620, 2190, 520, 310]
        )
        self.assertNotIn("梧桐里", str(result.plan.brief.data))
        # 在留出样本中明确指明首扇相反，必须覆盖习惯。
        final = self.preview("首扇铰链右", knowledge=book)
        self.assertEqual(final.plan.units[0].row["hinge"], "右")
        self.assertEqual(final.summary()["applied_count"], 4)
        self.materials(ROW.replace("C01", "N03").replace("暖白哑光", "其他饰面"))
        self.assertFalse(self.preview("按图做", knowledge=book).plan.brief.ready)

    async def test_checked_mcp_sample_and_stale_book(self):
        book = adopt(api.Knowledge(), style(room="玄关"))
        book = adopt(book, api.Rule("偏好", "layers", "AX-DIM", 5, "展厅图层", "蓝色标注"))
        api.save_knowledge(self.out, book, api.Knowledge().revision)
        args = dict(self.args, text="做4扇门，每格3层板", use_knowledge=True)
        async with self.client(allow_output=True, share_details=True) as c:
            generic = await self.call(c, "search_design_knowledge")
            self.assertEqual(generic["total"], 1)
            self.assertNotIn("审核员", str(generic))
            first = await self.call(c, "preview_design_sources", **args)
            self.assertEqual(first["applied_count"], 2)
            self.assertTrue(first["check"]["ready_for_sample"])
            self.assertFalse(
                (await self.call(c, "preview_design_sources", **dict(args, use_knowledge=False)))["check"][
                    "ready_for_sample"
                ]
            )
            bound = dict(args, design_id=first["design_id"])
            with patch.object(workflow.secrets, "randbelow", return_value=1234):
                result = await self.call(c, "draw_design_sample", **bound)
            folder = self.out / result["folder"]
            dxf = folder / workflow.SAMPLE_DXF
            self.assertEqual(ezdxf.readfile(dxf).layers.get("AX-DIM").color, 5)
            colors = list(api.learn_layers(dxf, "虚构图", "样式学习"))
            self.assertIn(("AX-DIM", 5), [(r.field, r.value) for r in colors])
            api.save_knowledge(
                self.out, book.decide(book.active[0].key, 1, "撤回", accept=False), book.revision
            )
            self.assertTrue((await c.call_tool("draw_design_sample", bound)).is_error)
            with self.assertRaisesRegex(ValueError, "知识"):
                api.deliver(
                    first["draft"],
                    self.out,
                    folder,
                    confirmed=True,
                    reviewer="试验",
                    code="00001234",
                    resolve_input=self.w.source,
                )
        async with self.client() as c:
            self.assertNotIn("search_design_knowledge", {t.name for t in (await c.list_tools()).tools})
