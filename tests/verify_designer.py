# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""独立虚构项目的偏好对照和 MCP 试画。默认离线，不接受外来文件，绝不执行出图确认。"""

import argparse
import base64
import getpass
import json
import os
import sys
import warnings
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import ezdxf

from drawing.ai_transport import Config, ProviderError
from drawing.assistant import model
from drawing.assistant.model import DEEPSEEK_MODEL, DEEPSEEK_URL
from drawing.assistant.session import Request, run_design
from drawing.files import checksum
from drawing.mcp.workspace import Workspace
from drawing.millwork.fields import example
from drawing.millwork.knowledge import Knowledge, learn_brief, save_knowledge
from drawing.millwork.sources import preview_design_sources
from drawing.sketch.preview import preview
from tests.test_design_sources import HEADER, rectangle

CASES = (
    ("玄关", "N31", 145, 1650, 2250, 565, (1, 3, 4, 2, "左")),
    ("餐厅", "S52", 235, 2370, 860, 435, (2, 1, 6, 2, "左")),
    ("玄关", "N77", 105, 1480, 2110, 550, (1, 3, 4, 2, "右")),
)
KEYS = ("dividers", "shelves", "doors", "gap", "hinge")


def history():
    book = Knowledge()
    for rule in learn_brief(example(), "虚构旧项目", "留出测试的已审核样本"):
        if rule.section == "cabinets":
            book = book.propose(rule)
            candidate = book.history[-1]
            book = book.decide(candidate.key, candidate.version, "虚构测试", accept=True)
    return book


def fixture(root, case):
    room, owner, left, width, height, depth, _ = case
    root.mkdir()
    ref, bom = root / "立面.dxf", root / "用料.csv"
    doc = ezdxf.new("R2018", units=4)
    rectangle(doc, "墙面 F91", 0, 0, 3650, 2620)
    rectangle(doc, "柜体 " + owner, left, 0, width, height)
    for note, pos in (
        ("项目名称 虚构柜样，需求版次 A09，尺寸依据 方案", (0, 2890)),
        (f"墙面 F91，房间 {room}，墙面位置 正面，前方净空 2700", (0, 2720)),
        (f"柜体 {owner}，深 {depth}", (left + 60, height - 105)),
    ):
        doc.modelspace().add_text(note, height=45).set_placement(pos)
    doc.saveas(ref)
    bom.write_text(HEADER + "\n" + owner + ",暖白哑光,18,9,2800,1220\n", "utf-8-sig")
    request = "按图做，材料按清单，其他沿用我的习惯"
    if owner == "N77":
        request += "，首扇铰链右"
    return ref, bom, request


def evaluate(folder, case, book):
    _, code, left, width, height, depth, expected = case
    ref, bom, text = fixture(folder, case)
    initial = (checksum(ref), checksum(bom))
    times = {False: [], True: []}
    results = {}
    # 交替运行，保证每组使用相同的原图、用料和原话。
    for enabled in (False, True, True, False, False, True):
        start = perf_counter()
        design = preview_design_sources(ref, bom, text, knowledge=book if enabled else None)
        times[enabled].append((perf_counter() - start) * 1000)
        row = design.plan.brief.data["cabinets"][0]
        if [row[k] for k in ("id", "x", "width", "height", "depth")] != [code, left, width, height, depth]:
            raise RuntimeError("历史偏好覆盖了现场值")
        results[enabled] = {
            "aligned": sum(row.get(k) == v for k, v in zip(KEYS, expected, strict=True)),
            "missing": sum(k not in row for k in KEYS),
            "applied": design.summary()["applied_count"],
            "ready": design.plan.brief.ready,
        }
    if results[False]["ready"] or not results[True]["ready"] or results[True]["aligned"] != len(KEYS):
        raise RuntimeError(f"{code} 留出样本与预期不符")
    if initial != (checksum(ref), checksum(bom)):
        raise RuntimeError("参考资料被改写")
    for enabled in times:
        results[enabled]["median_ms"] = round(median(times[enabled]), 2)
    return {"owner": code, "off": results[False], "on": results[True]}, (ref, bom, text)


def _mode(config):
    if config is None:
        return "offline"
    if config.local:
        return "loopback"
    if config.endpoint() != DEEPSEEK_URL or config.model != DEEPSEEK_MODEL:
        raise ValueError("实测仅允许本次指定的 DeepSeek 服务和模型。")
    return "deepseek"


def _receipt(raw, expected):
    """只记录服务返回的模型匹配情况及数值。响应原文、对话、密钥和图片均不落盘。"""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return {}
    if not isinstance(data, dict):
        return {}
    receipt = {"model_matches": data.get("model") == expected}
    usage = data.get("usage")
    if isinstance(usage, dict):
        keys = ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens")
        if all(type(usage.get(k)) is int and 0 <= usage[k] <= 10_000_000 for k in keys):
            if usage[keys[0]] == usage[keys[2]] + usage[keys[3]]:
                receipt["usage"] = {key: usage[key] for key in keys}
    return receipt


def passed(report):
    if not (
        report.get("verified")
        and report.get("input_unchanged")
        and report.get("phase") == "待确认"
        and "recheck_design_sample" in report.get("events", [])
        and "approve_and_draw" not in report["events"]
    ):
        return False
    calls = report["requests"]
    if report["mode"] == "offline":
        return not calls and not report["images"] and report["model"] is None
    expected = [1, 0, 1] if report["images"] else [0, 0, 0]
    if (
        [r["images"] for r in calls] != expected
        or report["independent_opinion"] != "reviewed"
        or report["model"]["calls"] != len(calls)
    ):
        return False
    if report["mode"] == "loopback":
        return True
    if report["mode"] != "deepseek" or not all(r.get("model_matches") and "usage" in r for r in calls):
        return False
    total = report["model"]
    return (
        total["model"] == DEEPSEEK_MODEL
        and total["usage_responses"] == len(calls)
        and total["input_tokens"] == sum(r["usage"]["prompt_tokens"] for r in calls)
        and total["output_tokens"] == sum(r["usage"]["completion_tokens"] for r in calls)
    )


def check(root, config=None, vision=False, *, consent=False):
    mode = _mode(config)
    if mode == "deepseek" and consent is not True:
        raise ValueError("实测需要本次发送和计费授权。")
    if vision and not config:
        raise ValueError("图片协议验证请选择回环或已授权的实测模式。")
    book = history()
    rows = []
    for case in CASES:
        row, inputs = evaluate(root / case[1], case, book)
        rows.append(row)
    ref, bom, text = inputs
    workspace = Workspace(ref.parent, True, False, True)
    save_knowledge(workspace.outputs(create=True), book, Knowledge().revision)
    if vision:
        # 使用程序自行生成的二维预览，不读取私有图片，也不从像素反推毫米。
        img = ref.with_name("虚构立面.png")
        img.write_bytes(base64.b64decode(preview(ref)["data"]))
        ref = img
        text = (
            "项目 尺寸依据 方案\n墙面 F91，房间 玄关，墙面位置 正面，宽 3650，高 2620，前方净空 2700\n"
            "柜体 N77，墙号 F91，左距 105，底高 0，宽 1480，高 2110，深 550，首扇铰链右"
        )
    originals = [checksum(p) for p in (ref, bom)]
    start = perf_counter()
    calls = []
    send = model.post_json

    async def track(active, body):
        # 不改动传输参数和服务返回值，也不根据命令行开关推断已发送的图片数量。
        content = body["messages"][-1]["content"]
        pictures = sum(p["type"] == "image_url" for p in content) if isinstance(content, list) else 0
        row = {"images": pictures}
        calls.append(row)
        raw = await send(active, body)
        row.update(_receipt(raw, active.model))
        return raw

    try:
        with patch.object(model, "post_json", new=track):
            result = run_design(
                workspace,
                Request(text, ref.name, bom.name, send_preview=vision),
                config=config,
                consent=mode == "loopback" or consent,
            )
    except ProviderError as exc:
        return {
            "synthetic": True,
            "mode": mode,
            "images": vision,
            "requests": calls,
            "verified": False,
            "input_unchanged": originals == [checksum(p) for p in (ref, bom)],
            "error": str(exc)[:250],
        }
    report = {
        "synthetic": True,
        "mode": mode,
        "requests": calls,
        "images": vision,
        "cases": rows,
        "events": result["events"],
        "phase": result["phase"],
        "input_unchanged": originals == [checksum(p) for p in (ref, bom)],
        "elapsed_s": round(perf_counter() - start, 3),
        "model": result["model"],
        "verified": result.get("sample", {}).get("verification", {}).get("matches", False),
        "independent_opinion": (result.get("opinion") or {}).get("decision"),
    }
    if not report["input_unchanged"] or "approve_and_draw" in report["events"]:
        raise RuntimeError("原稿或人工确认边界发生异常")
    return report


def _prompt_key(parser, vision):
    """仅在可隐藏输入的本机终端读取。不从管道接收，不写入环境变量。"""
    if sys.stdin is None or not sys.stdin.isatty():
        parser.error("请在本机交互终端输入项目专用密钥，不能从管道读取。未发送请求。")
    scope = "虚构文字与两张缩略图" if vision else "虚构文字，不含图片"
    print(f"本轮将向 {DEEPSEEK_URL} 发送{scope}，模型 {DEEPSEEK_MODEL}，可能计费。")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass("项目专用密钥（输入隐藏，直接回车取消） ")
    except (EOFError, OSError, KeyboardInterrupt, getpass.GetPassWarning):
        parser.error("已取消或当前终端无法隐藏输入。未发送请求。")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live", action="store_true", help="仅向 DeepSeek 官方端点发送本次新建的虚构案例")
    modes.add_argument("--loopback", action="store_true", help="仅连接本机模拟服务，不能用来验收真实模型")
    parser.add_argument("--consent", action="store_true", help="同意本次虚构案例的请求与可能产生的费用")
    parser.add_argument("--vision", action="store_true", help="另同意发送两次虚构图面缩略图")
    parser.add_argument(
        "--prompt-key", action="store_true", help="在本机交互终端隐藏输入项目密钥，仅本轮使用"
    )
    opts = parser.parse_args(argv)
    if opts.live != opts.consent or opts.vision and not (opts.live or opts.loopback):
        parser.error("本机模拟用 --loopback，实测须同时传入 --live --consent，发送缩略图另需 --vision。")
    if opts.prompt_key and not opts.live:
        parser.error("只有 --live --consent 可以选择 --prompt-key。")
    config = None
    if opts.live:
        key = _prompt_key(parser, opts.vision) if opts.prompt_key else os.getenv("DEEPSEEK_API_KEY")
        if not key:
            parser.error("缺少项目专用密钥，未发送请求。可在本机交互终端选择 --prompt-key。")
        config = Config(DEEPSEEK_URL, DEEPSEEK_MODEL, key, timeout=90)
        try:
            config.endpoint()
        except ProviderError as exc:
            parser.error(str(exc))
    root = Path(__file__).resolve().parents[1] / ".phase1-cache" / ("designer-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print(root.name, flush=True)
    if opts.loopback:
        from tests.benchmark_studio import simulated_model

        with simulated_model() as (local, sent, _, _):
            report = check(root, local, opts.vision)
            if len(sent) != len(report["requests"]):
                raise RuntimeError("回环请求数与本机记录不一致")
    else:
        report = check(root, config, opts.vision, consent=opts.consent)
    report["flow_passed"] = passed(report)
    report["provider_billing"] = None
    raw = json.dumps(report, indent=2, ensure_ascii=False)
    (root / "result.json").write_text(raw, encoding="utf8")
    print(raw)
    return 0 if report["flow_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
