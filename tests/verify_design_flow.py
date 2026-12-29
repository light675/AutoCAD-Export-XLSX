# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在独立目录通过内置 MCP、虚构校样和真实 AutoCAD 验证完整交付。绝不处理外来试画。"""

import json
import tempfile
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from drawing.assistant.approval import approve_design
from drawing.assistant.session import Request, run_design
from drawing.files import checksum
from drawing.mcp.workspace import FOLDER, Workspace
from drawing.millwork import workflow
from drawing.millwork.knowledge import Knowledge, Rule, save_knowledge
from tests.test_design_sources import HEADER, ROW, reference_dxf


def main():
    start = perf_counter()
    root = Path(__file__).resolve().parents[1] / ".phase1-cache" / ("flow-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print("run", root.name, flush=True)
    tempfile.tempdir = str(root)
    ref, bom = root / "参考立面.dxf", root / "用料.csv"
    reference_dxf(ref)
    bom.write_text(HEADER + "\n" + ROW + "\n", "utf-8-sig")
    fingerprints = [checksum(p) for p in (ref, bom)]
    workspace = Workspace(root, True, True, True)
    book = Knowledge().propose(Rule("案例", "cabinets", "hinge", "左", "独立样板", "首扇靠墙", room="玄关"))
    book = book.decide(book.history[-1].key, 1, "虚构测试", accept=True)
    save_knowledge(workspace.outputs(create=True), book, Knowledge().revision)
    req = Request("做4扇门，每格3层板", ref.name, bom.name)
    # 仅在此次新建的虚构样板生成时固定测试输入，生产代码仍使用随机校样码并校验整份记录。
    with patch.object(workflow.secrets, "randbelow", return_value=78451):
        result = run_design(workspace, req, progress=print)
    if result["phase"] != "待确认" or not result["design"]["applied_count"]:
        raise SystemExit("试画未通过")
    job = result["job"]
    try:
        approve_design(
            workspace, job["folder"], job["brief_id"], reviewer="虚构测试", code="11111111", confirmed=True
        )
    except ValueError as exc:
        if "确认码" not in str(exc):
            raise
    else:
        raise SystemExit("人工校样校验失效")
    delivery = approve_design(
        workspace,
        job["folder"],
        job["brief_id"],
        reviewer="虚构测试",
        code="00078451",
        confirmed=True,
        progress=print,
    )
    if delivery["phase"] != "整套已复测":
        raise SystemExit(delivery["message"])
    folder = root / FOLDER / delivery["job"]["folder"]
    report = {
        "synthetic": True,
        "input_unchanged": fingerprints == [checksum(p) for p in (ref, bom)],
        "seconds": round(perf_counter() - start, 2),
        "model": result["model"],
        "events": result["events"] + delivery["events"],
        "applied": result["design"]["applied_count"],
        "sample": job["verification"],
        "delivered": delivery["audit"]["summary"],
        "files": {p.name: checksum(p) for p in folder.iterdir() if p.is_file()},
    }
    raw = json.dumps(report, ensure_ascii=False, indent=2)
    (root / "result.json").write_text(raw, "utf8")
    print(report["delivered"], "unchanged", report["input_unchanged"], "seconds", report["seconds"])
    if not report["input_unchanged"]:
        raise SystemExit("输入被修改")


if __name__ == "__main__":
    main()
