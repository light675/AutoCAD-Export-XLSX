# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""校验打包手册、可填写的例子和接口说明。"""

import json
import re
import tempfile
import unittest
from pathlib import Path

from drawing.manual import GUIDES
from drawing.millwork.interview import local_notes
from drawing.millwork.plan import plan_house

ROOT = Path(__file__).resolve().parents[1]


def snippets(name, kind):
    guide = (ROOT / "docs" / (name + ".md")).read_text(encoding="utf-8")
    fence = chr(96) * 3
    return re.findall(fence + kind + "\n(.*?)" + fence, guide, re.S)


class HelpContents(unittest.TestCase):
    def test_manual_sources_and_standalone_paths(self):
        from build_windows import copy_text

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(len({g.output for g in GUIDES}), len(GUIDES))
            for guide in GUIDES:
                original = guide.read(ROOT, packaged=False)
                self.assertGreater(len(original), 700)
                self.assertIn("重新解压", guide.read(base, packaged=True))
                target = base / guide.output
                target.parent.mkdir(exist_ok=True, parents=True)
                copy_text(ROOT / guide.source, target)
                self.assertEqual(original, guide.read(base, packaged=True))

    def test_copyable_conversation_is_a_complete_brief(self):
        (example,) = snippets("WOODWORK", "text")
        ready = plan_house(local_notes(example).draft())
        self.assertTrue(ready.brief.ready)
        self.assertEqual({u.key for u in ready.units}, {"H01", "C01", "T01"})
        self.assertEqual(ready.walls["W01"]["width"], 4850)

    def test_all_public_routes_and_tools_are_documented(self):
        from drawing.api.protocol import POST_ROUTES

        api, mcp = [(ROOT / "docs" / (n + ".md")).read_text(encoding="utf8") for n in ("API", "MCP")]
        for route in POST_ROUTES:
            self.assertIn("POST " + route.removeprefix("/v1"), api)
        config = json.loads(snippets("MCP", "json")[0])["mcpServers"]["cad-export"]
        self.assertEqual(config["args"][:2], ["--mcp", "--workspace"])
        self.assertNotIn("--allow-output", config["args"])
        for f in ("server", "documents", "millwork", "design", "sketch", "intake"):
            src = (ROOT / "drawing" / "mcp" / (f + ".py")).read_text(encoding="utf8")
            for tool in re.findall(r"@expose\([^\n]+\)\s+def (\w+)\(", src):
                self.assertIn(tool, mcp)
        for snippet in snippets("API", "python"):
            compile(snippet, "API.md", "exec")
