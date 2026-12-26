# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""验证补名、词表筛选和人工批准后的另存流程，仅使用合成输入。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import PatternFill
from openpyxl.worksheet.formula import ArrayFormula

from drawing.naming.provider import (
    Config,
    ProviderError,
    make_body,
    parse_response,
    request_names,
    request_prepared,
    safe_rows,
)
from drawing.naming.save import write_names
from drawing.naming.source import inspect_table
from drawing.naming.suggest import plan_names, suggest
from drawing.naming.terms import terms
from drawing.naming.types import Item, checked_name
from drawing.xlsx_xml import parse


def item(row=2, name="", sizes=(800, 410, 18), **kwargs):
    return Item(f"S1R{row}", "下料", row, 2, name=name, sizes=sizes, **kwargs)


class Matching(unittest.TestCase):
    def test_context_and_longest_match(self):
        for text in (
            "开背板槽",
            "不含背板",
            "底板留槽",
            "预留门板位置",
            "侧板现场对接",
            "doorway",
            "书柜包装",
            "随门板包装",
        ):
            self.assertEqual(terms(text), [], text)
        for text, result in {
            "Left gable": "左侧板",
            "衣柜 活动搁板": "活动层板",
            "抽屉底板": "抽屉底板",
            "柜门": "门板",
            "书柜层板": "层板",
        }.items():
            self.assertEqual(terms(text), [result], text)
        self.assertEqual(terms("左侧板/右侧板"), ["左侧板", "右侧板"])

    def test_exact_and_conflicting_evidence(self):
        rows = [
            item(2, raw="左侧板800×410×18=2"),
            item(3, code="a 11", sizes=(410, 800, 18)),
            item(4, code="A11", notes="底板"),
            item(5, code="A11", raw="底板800×410×18=2"),
            item(6, notes="左侧板和右侧板"),
            item(7, notes="侧板"),
            item(8, name="原名"),
        ]
        result, problems = suggest(rows, [item(9, "顶板", code="A11")])
        self.assertEqual(
            {k: s.name for k, s in result.items()}, {"S1R2": "左侧板", "S1R3": "顶板", "S1R7": "侧板"}
        )
        self.assertTrue(all(x.reliable for x in result.values()))
        self.assertEqual(set(problems), {"S1R4", "S1R5", "S1R6"})

    def test_size_alone_is_not_reliable(self):
        p, _ = suggest([item()], [item(7, "层板")])
        self.assertFalse(p["S1R2"].reliable)
        p, amb = suggest([item(code="F")], [item(7, "底板", code="F"), item(8, "顶板", code="F")])
        self.assertEqual(p, {})
        self.assertCountEqual(amb["S1R2"], ["底板", "顶板"])
        p, _ = suggest(
            [item(code="F", sizes=(800, 410, None))], [item(7, "底板", code="F", sizes=(410, 800, None))]
        )
        self.assertFalse(p["S1R2"].reliable)

    def test_nearby_consensus_requires_enough_samples(self):
        reference = [item(i, "固定层板", (800 + i, 410, 18)) for i in range(3, 12)]
        self.assertEqual(suggest([item()], reference[:7])[0], {})
        pred, _ = suggest([item()], reference)
        self.assertEqual(pred["S1R2"].name, "固定层板")
        self.assertEqual(pred["S1R2"].method, "本地近邻")
        self.assertFalse(pred["S1R2"].reliable)
        for dims in ((2000, 700, 18), (800, 410, 9), (800, 410, 500)):
            self.assertEqual(suggest([item(sizes=dims)], reference)[0], {})

    def test_unsafe_or_placeholder_name(self):
        for value in (
            "",
            "待补",
            "？",
            "--",
            "x" * 81,
            "=1+1",
            "＋1",
            "-3+2",
            "@url",
            " x\nb",
            "ab\u200bc",
            1,
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                checked_name(value)
        self.assertEqual(checked_name("  层板 B（右） "), "层板 B（右）")
        pred, _ = suggest([item()], [item(3, "客户 123456789"), item(4, "=2+2")])
        self.assertFalse(pred)


class Copies(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.csv = self.base / "明细.csv"
        self.workbook = self.base / "原表.xlsx"

    def test_csv_field_patch_preserves_quotes_bom_and_embedded_newline(self):
        for encoding in ("utf-8", "utf-8-sig", "utf-16", "gb18030", "utf-16-be"):
            with self.subTest(encoding=encoding):
                original = (
                    "sep=;\r\n编号;长(cm);宽(cm);厚;名称;备注\r\n"
                    'A;80;41;18;"";"开槽\n贴""边"\r\nB;78;43;9;背板;原有'
                )
                mark = b"\xfe\xff" if encoding == "utf-16-be" else b""
                source = mark + original.encode(encoding)
                self.csv.write_bytes(source)
                doc = inspect_table(self.csv)
                self.assertEqual(doc.missing[0].sizes, (800, 410, 18))
                target = write_names(doc, {"S1R2": '层板";B'})
                expected = original.replace(';"";', ';"层板"";B";')
                self.assertEqual(target.read_bytes(), mark + expected.encode(encoding))
                self.assertEqual(self.csv.read_bytes(), source)
                self.assertEqual(len(inspect_table(target).missing), 0)

    def test_append_csv_column_to_ragged_old_table(self):
        self.csv.write_text(
            "下料汇总\n短边(mm),长边(mm),备注/文字,工艺标签\n310,700,层板,封边\n350,705,门板\n\n合计,1405\n",
            encoding="utf8",
        )
        plan = plan_names(self.csv)
        self.assertTrue(plan.source.headers["CSV"].append)
        self.assertEqual(len(plan.source.missing), 2)
        out = write_names(plan.source, {"S1R3": "层板"}, self.csv)
        self.assertNotEqual(self.csv, out)
        self.assertEqual(out.name, "明细_2.csv")
        self.assertEqual(
            out.read_text(encoding="utf8").splitlines()[1], '短边(mm),长边(mm),备注/文字,工艺标签,"部件名称"'
        )
        self.assertEqual([s.key for s in inspect_table(out).missing], ["S1R4"])

    def test_reject_stale_and_nonempty_targets(self):
        self.csv.write_text("名称,长,宽\n,700,400\n抽面,786,380\n", encoding="utf8")
        doc = inspect_table(self.csv)
        for edits in ({}, {"S1R3": "覆盖"}, {"S1R20": "空行"}, {"S1R2": "=2+2"}):
            with self.assertRaises(ValueError):
                write_names(doc, edits)
        with self.assertRaises(ValueError):
            write_names(doc, {"S1R2": "测试"}, self.workbook)
        with self.assertRaises(ValueError):
            plan_names(self.csv, self.csv)
        self.csv.write_text("名称,长,宽\n,710,400\n抽面,786,380\n", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "重新读取"):
            write_names(doc, {"S1R2": "测试"})
        self.assertEqual(list(self.base.iterdir()), [self.csv])

    def test_reject_multiple_dimension_or_name_headers(self):
        for heading in ("名称,品名,长,宽", "板件编号,长,长度,宽"):
            self.csv.write_text(heading + "\na,,410,750\n", encoding="utf8")
            with self.assertRaises(ValueError):
                inspect_table(self.csv)

    def test_merged_formula_array_protected_and_hidden(self):
        book = Workbook()
        ws = book.active
        ws.title = "单据"
        ws.append(["编号", "部件名称", "长", "宽", "数量", "面积"])
        for r in range(2, 10):
            ws.append([f"K{r}", None, 800, 410, 1, f"=C{r}*D{r}"])
        ws.merge_cells("B2:B3")
        ws["B4"] = '=IF(C4>0,"","层板")'
        ws["B5"] = ArrayFormula("B5:B6", "=C5:C6")
        ws["B7"] = "已有"
        ws["B8"].fill = PatternFill(patternType="solid", fgColor="11AB99")
        locked = book.copy_worksheet(ws)
        locked.title = "保护"
        locked.protection.sheet = True
        hidden = book.copy_worksheet(ws)
        hidden.sheet_state = "hidden"
        book.save(self.workbook)
        book.close()
        original = self.workbook.read_bytes()
        doc = inspect_table(self.workbook)
        self.assertEqual([i.key for i in doc.missing], ["S1R8", "S1R9"])
        self.assertEqual(len(doc.skipped), 2)
        out = write_names(doc, {"S1R8": "左右 & <角板>"})
        self.assertEqual(original, self.workbook.read_bytes())
        with ZipFile(self.workbook) as before, ZipFile(out) as after:
            self.assertEqual(before.namelist(), after.namelist())
            self.assertEqual(
                [n for n in before.namelist() if before.read(n) != after.read(n)],
                ["xl/worksheets/sheet1.xml"],
            )
        book = load_workbook(out)
        self.addCleanup(book.close)
        ws = book.active
        self.assertEqual(ws["B8"].value, "左右 & <角板>")
        self.assertTrue(ws["B8"].fill.fgColor.rgb.endswith("11AB99"))
        self.assertEqual(ws["F8"].value, "=C8*D8")
        self.assertEqual(ws["B5"].value.ref, "B5:B6")
        self.assertIn("B2:B3", ws.merged_cells)

    def test_insert_xlsx_column_and_extend_filter(self):
        book = Workbook()
        ws = book.active
        ws.append(["编号", "规格", "数量", "备注"])
        ws.append(["D2", "800×410×18", 5, "后板"])
        ws.append(["D3", "750×210×18", 1, None])
        ws.auto_filter.ref = "A1:D3"
        book.save(self.workbook)
        book.close()
        plan = plan_names(self.workbook)
        self.assertEqual(plan.suggestions["S1R2"].name, "背板")
        out = write_names(plan.source, {"S1R2": "背板"})
        book = load_workbook(out)
        self.addCleanup(book.close)
        ws = book.active
        self.assertEqual(ws["E1"].value, "部件名称")
        self.assertEqual(ws["E2"].value, "背板")
        self.assertIsNone(ws["E3"].value)
        self.assertEqual(ws.auto_filter.ref, "A1:E3")
        self.assertGreater(ws.column_dimensions["E"].width, 16)

    def test_linked_ledger_and_two_level_header(self):
        book = Workbook()
        first = book.active
        first.title = "报价单"
        first.append(["编号", "部件名称", "规格"])
        first.append([None, None, "长", "宽", "厚"])
        first.merge_cells("C1:E1")
        second = book.create_sheet("明细台账")
        second.append(["编号", "对应报价表行", "名称", "长", "宽", "厚"])
        for i, (printed, ledger) in enumerate(((None, None), ("左侧板", None), (None, "背板")), 3):
            first.append([str(i), printed, 800, 400, 18])
            second.append([str(i), i, ledger, 800, 400, 18])
        book.save(self.workbook)
        book.close()
        plan = plan_names(self.workbook)
        self.assertEqual(len(plan.source.missing), 3)
        self.assertEqual(len(plan.source.missing[0].linked), 1)
        self.assertEqual(plan.suggestions["S2R3"].name, "左侧板")
        self.assertEqual(plan.suggestions["S1R5"].name, "背板")
        out = write_names(plan.source, {"S1R3": "活动层板", "S2R3": "左侧板", "S1R5": "背板"})
        self.assertEqual(len(inspect_table(out).missing), 0)

    def test_quote_placeholder_and_ledger_are_one_change(self):
        from csv_to_quote_xlsx import LEDGER, QUOTE
        from desktop_engine import export_to_stage
        from desktop_models import Project

        self.csv.write_text(
            "编号,名称,长,宽,厚,数量,原始行\nA01,,740,350,18,1,层板740×350×18=1\n", encoding="utf8"
        )
        result = export_to_stage(self.csv, self.base, Project())
        plan = plan_names(self.base / result.workbook)
        self.assertEqual(len(plan.source.missing), 1)
        row = plan.source.missing[0]
        self.assertEqual(row.name, "待补名称")
        self.assertEqual(plan.suggestions[row.key].name, "层板")
        saved = write_names(plan.source, {row.key: "层板"})
        book = load_workbook(saved)
        self.addCleanup(book.close)
        self.assertEqual(book[QUOTE]["C10"].value, "层板")
        self.assertEqual(book[LEDGER]["F5"].value, "层板")
        self.assertEqual(book[QUOTE]["M10"].value, "待核")

    def test_no_dtd(self):
        with self.assertRaises(ValueError):
            parse(b'<!DOCTYPE root [<!ENTITY sample "example">]><root>&sample;</root>')


def reply(entries):
    message = json.dumps({"names": entries}, ensure_ascii=False)
    return json.dumps({"choices": [{"message": {"content": message}}]}).encode()


class AssistantContract(unittest.TestCase):
    def setUp(self):
        self.source = item(
            notes="客户甲 12345678910 不许泄露 双面 左侧板", code="私人编号", layer="图层_私人"
        )
        self.prepared = safe_rows([self.source])[0]

    def test_serialization_excludes_free_text(self):
        self.assertEqual(
            self.prepared, {"id": "S1R2", "mm": [800, 410, 18], "qty": None, "hints": ["左侧板", "双面"]}
        )
        self.assertFalse(safe_rows([replace(self.source, name="已有")]))
        body = make_body([self.prepared], "demo", True)
        self.assertEqual(body["response_format"]["type"], "json_schema")
        content = json.dumps(body, ensure_ascii=False)
        for word in ("客户甲", "12345678910", "私人", "不许泄露", "下料"):
            self.assertNotIn(word, content)
        with patch.dict(os.environ, {"CAD_EXPORT_AI_KEY": "sample-key", "CAD_EXPORT_AI_STRUCTURED": "1"}):
            config = Config.environment()
        self.assertNotIn("sample-key", repr(config))
        self.assertTrue(config.structured)

    def test_endpoints(self):
        for url in (
            "https://example.org",
            "https://example.org/v1/",
            "https://example.org/v1/chat/completions",
        ):
            self.assertEqual(Config(url, "demo").endpoint(), "https://example.org/v1/chat/completions")
        for url in ("http://localhost:8001", "http://127.0.0.1", "http://[::1]:8000/v1"):
            self.assertTrue(Config(url, "demo").local)
            self.assertTrue(Config(url, "demo").endpoint().endswith("/chat/completions"))
        for url in (
            "http://example.org",
            "http://127.0.0.1.example.org",
            "https://bad:password@host",
            "file:///x",
            "http://",
            "http://127.0.0.1:0",
            "https://host/path?key=abc",
            "https://host\n/",
        ):
            with self.subTest(url=url), self.assertRaises(ProviderError):
                Config(url, "demo").endpoint()

    def test_untrusted_prepared_rows(self):
        config = Config("http://localhost:8080", "demo")
        for changed in (
            {"id": "x"},
            {"id": "S1R2 姓名"},
            {"customer": "甲"},
            {"hints": ["客户甲"]},
            {"mm": [1, "2", 3]},
            {"mm": [1, 2]},
            {"qty": True},
            {"qty": -1},
            {"mm": [float("nan"), 1, 2]},
        ):
            with self.subTest(fields=changed), patch("drawing.naming.provider._post") as network:
                with self.assertRaises(ProviderError):
                    request_prepared(config, [self.prepared | changed])
                network.assert_not_called()

    def test_response_validation(self):
        valid = {"id": "S1R2", "name": "左侧板", "confidence": 1.0}
        self.assertFalse(parse_response(reply([valid]), {"S1R2"})["S1R2"].reliable)
        self.assertFalse(parse_response(reply([valid | {"name": ""}]), {"S1R2"}))
        for rows in (
            [],
            [valid, valid],
            [valid | {"id": "S1R4"}],
            [valid | {"name": "=1+1"}],
            [valid | {"confidence": True}],
            [valid | {"confidence": 1.2}],
            [valid | {"qty": 20}],
        ):
            with self.subTest(rows=rows), self.assertRaises(ProviderError):
                parse_response(reply(rows), {"S1R2"})

    def test_transport_batch_conflicts_and_redirect(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers.get("Authorization"), payload))
                if self.path.startswith("/redirect"):
                    self.send_response(302)
                    self.send_header("Location", "/unexpected")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                names = payload["messages"][-1]["content"].splitlines()[-1]
                records = json.loads(names)["names"]
                self.wfile.write(reply([r | {"name": "左侧板"} for r in records]))

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2.0)
        self.addCleanup(server.shutdown)
        config = Config(f"http://127.0.0.1:{server.server_port}/v1", "demo", "demo-key", batch=2)
        results = request_names(config, [self.source, item(3, notes="右侧板"), item(4, notes="铰链")])
        self.assertEqual(list(results), ["S1R2"])
        self.assertEqual(len(received), 2)
        self.assertEqual(received[0][:2], ("/v1/chat/completions", "Bearer demo-key"))
        with self.assertRaisesRegex(ProviderError, "重定向"):
            request_names(
                replace(config, base_url=config.base_url.replace("/v1", "/redirect")), [self.source]
            )
        self.assertEqual(len(received), 3)
