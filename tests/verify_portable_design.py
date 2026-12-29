# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从外部 stdio 客户端核对便携版绘图工具。只用脚本自建的虚构项目，不授权 DWG。"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import threading
from pathlib import Path
from uuid import uuid4

from build_windows import APP_TITLE, ROOT, clean_environment, sha256
from drawing.mcp.workspace import FOLDER
from drawing.millwork.workflow import SAMPLE_DXF
from tests.test_design_sources import HEADER, ROW, TEXT, reference_dxf
from tests.verify_portable import require, verify


def exercise(exe, folder, write):
    ref, bom = folder / "参考立面.dxf", folder / "材料清单.csv"
    reference_dxf(ref)
    bom.write_text(f"{HEADER}\n{ROW}\n", encoding="utf-8-sig")
    inputs = {p.name: sha256(p) for p in (ref, bom)}
    args = {"reference": ref.name, "materials": bom.name, "text": TEXT}
    command = [str(exe), "--workspace", str(folder), "--share-details"]
    if write:
        command.append("--allow-output")
    env = clean_environment()
    temp = folder.parent / "tmp"
    temp.mkdir()
    env.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp), XDG_CACHE_HOME=str(temp))
    report = {"synthetic": True, "sha256": sha256(exe), "write": write, "events": []}
    with subprocess.Popen(
        command,
        cwd=folder,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as child:
        timeout = threading.Timer(90, child.kill)
        timeout.start()
        serial = 0

        def rpc(method, **params):
            nonlocal serial
            serial += 1
            payload = {"jsonrpc": "2.0", "method": method, "params": params}
            if method != "notifications/initialized":
                payload["id"] = serial
            child.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf8"))
            child.stdin.flush()
            while "id" in payload:
                line = child.stdout.readline()
                require(bool(line), "stdio 提前退出")
                reply = json.loads(line)
                if reply.get("id") == serial:
                    require("error" not in reply, method)
                    return reply["result"]

        def call(name, **kwargs):
            reply = rpc("tools/call", name=name, arguments=kwargs)
            require(not reply.get("isError"), name)
            report["events"].append(name)
            return reply["structuredContent"]

        try:
            hello = rpc(
                "initialize",
                protocolVersion="2025-11-25",
                capabilities={},
                clientInfo={"name": "portable-design-check", "version": "1"},
            )
            report["protocol"] = hello["protocolVersion"]
            rpc("notifications/initialized")
            status = call("cad_status")
            require(
                status["write"] is write and status["share_details"] and not status["dwg_allowed"], "授权"
            )
            tools = {t["name"]: t["annotations"]["readOnlyHint"] for t in rpc("tools/list")["tools"]}
            report["tools"] = len(tools)
            require("approve_and_draw" not in tools and "measure_dwg" not in tools, "DWG 隔离")
            for name in ("draw_design_sample", "draw_sketch", "complete_drawing"):
                require((name in tools) == write and not tools.get(name), name)
            require(write or all(tools.values()), "只读限制")
            require({row["name"] for row in call("list_inputs")["files"]} == set(inputs), "样例目录")
            guide = call("sketch_actions")
            report.update(create=len(guide["create"]), edit=len(guide["edit"]))
            require(guide["unit"] == "mm" and "dimension" in guide["create"], "绘图单位与标注")
            require(call("search_design_knowledge")["total"] == 0, "空白项目知识库")
            for text in ("做4扇门", TEXT + "，宽1500"):
                bad = call("preview_design_sources", **dict(args, text=text))
                require(not bad["check"]["ready_for_sample"], "缺项和冲突")
            plan = call("preview_design_sources", **args)
            require(plan["check"]["ready_for_sample"], "资料合并")
            row = plan["draft"]["cabinets"][0]
            keys = ("id", "width", "height", "depth", "doors", "shelves", "hinge")
            report["design"] = {k: row[k] for k in keys}
            require(list(report["design"].values()) == ["C01", 1540, 2350, 580, 4, 3, "左"], "柜体字段")
            view = call("preview_drawing", source=ref.name, source_sha256=inputs[ref.name], width=640)
            png = base64.b64decode(view["data"], validate=True)
            require(png.startswith(b"\x89PNG\r\n\x1a\n") and view["width"] == 640, "预览图")
            require(not (folder / FOLDER).exists(), "预览不得写出")
            if write:
                args["design_id"] = plan["design_id"]
                job = call("draw_design_sample", **args)
                check = call("recheck_design_sample", **args, sample=job["folder"])
                measured = check["verification"]
                require(job["phase"] == "待确认" and "user_code" not in str(job), "人工确认")
                require(measured["matches"] and measured["measured_pieces"] == 4, "试画实测")
                require(
                    sha256(folder / FOLDER / job["folder"] / SAMPLE_DXF) == measured["sha256"], "试画副本"
                )
                report["measured_pieces"] = measured["measured_pieces"]
                draft = call(
                    "draw_sketch", operations=[{"op": "rectangle", "start": [0, 0], "end": [800, 600]}]
                )
                first = {"source": draft["folder"], "source_sha256": draft["source_sha256"]}
                require(call("review_drawing", **first)["additions"] == 2, "草图审查")
                done = call("complete_drawing", **first)
                digest = done["source_sha256"]
                review = call("review_drawing", source=done["folder"], source_sha256=digest)
                require(
                    not review["errors"] and not review["additions"] and review["dimensions"] == 2, "补标复审"
                )
                parent = call("previous_drawing", job=done["folder"], source_sha256=digest)
                require(all(parent[k] == v for k, v in first.items()), "保留上版")
                require(not list(folder.rglob("*.dwg")) and call("list_inputs")["job_count"] == 3, "作业范围")
                report["dimensions"] = review["dimensions"]
            else:
                require(set(folder.iterdir()) == {ref, bom}, "只读目录内容")
        finally:
            try:
                child.stdin.close()
                child.wait(timeout=15)
            finally:
                timeout.cancel()
                if child.poll() is None:
                    child.kill()
                    child.wait()
    require(child.returncode == 0, "stdio 退出")
    require(inputs == {p.name: sha256(p) for p in (ref, bom)}, "原图与用料保持不变")
    return {**report, "input_unchanged": True, "exit": child.returncode}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="已知来源的本机构建或候选目录")
    parser.add_argument("--write", action="store_true", help="在独立虚构项目内额外试画、复审和补标")
    opts = parser.parse_args()
    root = opts.directory.resolve()
    manifest = verify(root)
    app = (root / "dist" if (root / "dist").is_dir() else root) / APP_TITLE
    run = ROOT / ".phase1-cache" / ("portable-design-" + uuid4().hex[:10])
    print(run.name, flush=True)
    folder = run / "绘图 练习"
    folder.mkdir(parents=True)
    exe = app / (APP_TITLE + "MCP.exe")
    result = exercise(exe, folder, opts.write)
    require(result["sha256"] == manifest["entries"][exe.name]["sha256"] == sha256(exe), "MCP 程序指纹")
    raw = json.dumps(result, ensure_ascii=False, indent=2)
    (run / "result.json").write_text(raw, encoding="utf8")
    print(raw)


if __name__ == "__main__":
    main()
