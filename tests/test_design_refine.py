# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""初审、缺标修复、复核和不可自动修复的篡改。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ezdxf

from drawing import api
from drawing.mcp.workspace import FOLDER
from drawing.millwork import workflow
from tests.test_design_sources import TEXT, _Fixture


class Refinement(_Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.prepare()

    @staticmethod
    def damage(fn, *, extra=False):
        def write(*args, **kwargs):
            result = fn(*args, **kwargs)
            file = args[1] / workflow.SAMPLE_DXF
            doc = ezdxf.readfile(file)
            space = doc.modelspace()
            dims = space.query("DIMENSION")
            space.delete_entity(dims[0])
            if extra:
                dims[1].dxf.text = "999"
            doc.saveas(file)
            return result

        return write

    async def test_real_missing_dimension_fixed_followed_by_fresh_measurement(self):
        async with self.client(allow_output=True, share_details=True) as c:
            info = await self.call(c, "preview_design_sources", **self.args)
            args = dict(self.args, design_id=info["design_id"])
            with patch.object(workflow, "_make", self.damage(workflow._make)):
                job = await self.call(c, "draw_design_sample", **args)
            review = job["verification"]
            self.assertEqual(review["restored_dimensions"], 1)
            self.assertFalse(review["initial_matches"])
            self.assertTrue(review["matches"])
            self.assertNotEqual(review["first_sha256"], review["sha256"])
            args["sample"] = job["folder"]
            final = await self.call(c, "recheck_design_sample", **args)
            self.assertEqual(final["verification"]["dimensions"], review["initial_dimensions"] + 1)
            self.assertEqual(sum(r["measured_count"] for r in final["parts"]), 4)
            for r in final["parts"]:
                self.assertEqual(r["formula_mm"], r["measured_mm"])
            self.assertNotIn("user_code", str(final))
            self.assertNotIn(str(self.root), str(final))
            self.bom.write_text("材料改变", encoding="utf8")
            self.assertTrue((await c.call_tool("recheck_design_sample", args)).is_error)

    def test_altered_dimension_is_not_silently_reset(self):
        result = self.preview()
        with (
            patch.object(workflow, "_make", self.damage(workflow._make, extra=True)),
            self.assertRaises(ValueError),
        ):
            api.draw_design_sample(self.ref, self.bom, TEXT, result.design_id, self.root / FOLDER)
        self.assertEqual(list((self.root / FOLDER).iterdir()), [])
