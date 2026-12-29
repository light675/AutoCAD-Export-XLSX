# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""离线校样、回环模型协议和中止延迟的可重复对照。只用自产样本，不发起外网请求。"""

from __future__ import annotations

import json
import select
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median
from time import perf_counter, process_time
from uuid import uuid4

from drawing.ai_transport import Config
from drawing.assistant.demo import MATERIALS, REFERENCE, REQUEST, create_example
from drawing.assistant.session import Request, run_design
from drawing.files import checksum
from drawing.mcp.workspace import Workspace
from tests.test_design_session import NOTES, response

WAIT = 2.0


def peak_rss_mib():
    """进程启动以来的峰值工作集，包含导入、MCP 及同一进程内的回环服务器。"""
    if sys.platform == "win32":
        import ctypes as ct
        from ctypes.wintypes import DWORD, HANDLE

        class Counters(ct.Structure):
            _fields_ = [
                ("cb", DWORD),
                ("faults", DWORD),
                ("peak_working_set", ct.c_size_t),
                ("rest", ct.c_size_t * 7),
            ]

        info = Counters()
        info.cb = ct.sizeof(info)
        current = ct.windll.kernel32.GetCurrentProcess
        current.restype = HANDLE
        read = ct.windll.psapi.GetProcessMemoryInfo
        read.argtypes = [HANDLE, ct.POINTER(Counters), DWORD]
        if not read(current(), ct.byref(info), info.cb):
            raise ct.WinError()
        total = info.peak_working_set
    else:
        import resource

        total = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    return round(total / 2**20, 2)


@contextmanager
def simulated_model(*, stop=False):
    """固定三步协议回包。中止组收齐第一个请求后立刻点停，最长 2 秒后回包。"""
    cancel = threading.Event()
    disconnected = threading.Event()
    sent = []
    replies = (
        response("preview_design_sources", {"items": [], "appearance": ""}),
        response("draw_design_sample", {}),
        response("record_review", NOTES),
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            sent.append((perf_counter(), len(payload)))
            if stop:
                cancel.set()
                if select.select([self.connection], [], [], WAIT)[0]:
                    try:
                        if not self.connection.recv(1):
                            disconnected.set()
                    except ConnectionResetError:
                        disconnected.set()
                    return
            raw = replies[len(sent) - 1]
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            yield Config(f"http://127.0.0.1:{server.server_port}", "fixture-v4"), sent, cancel, disconnected
        finally:
            server.shutdown()
            worker.join()


def timed(work, req, config=None):
    elapsed, cpu = perf_counter(), process_time()
    result = run_design(work, req, config=config, consent=config is not None)
    wall_ms = (perf_counter() - elapsed) * 1000
    cpu_ms = (process_time() - cpu) * 1000
    if (
        result["phase"] != "待确认"
        or result["sample"]["verification"]["matches"] is not True
        or result["sample"]["verification"]["measured_pieces"] != 4
        or "approve_and_draw" in result["events"]
        or result["events"].count("recheck_design_sample") != 1
    ):
        raise RuntimeError("对照试画结果异常")
    return {
        "wall_ms": round(wall_ms, 2),
        "cpu_ms": round(cpu_ms, 2),
        "calls": (result.get("model") or {}).get("calls", 0),
        "mcp_steps": len(result["events"]),
        "process_peak_mib": peak_rss_mib(),
    }


def run(folder, repeats=5):
    work = Workspace(folder, True, False, True)
    req = Request(REQUEST, REFERENCE, MATERIALS)
    files = (folder / REFERENCE, folder / MATERIALS)
    before = [checksum(p) for p in files]
    samples = {"offline": [], "loopback": [], "cancel": []}
    for i in range(repeats + 1):
        for online in (False, True) if i % 2 == 0 else (True, False):
            if online:
                with simulated_model() as (config, sent, _, _):
                    row = timed(work, req, config)
                    if len(sent) != row["calls"] or len(sent) != 3:
                        raise RuntimeError("回环调用数异常")
                    row["payload_bytes"] = sum(length for _, length in sent)
            else:
                row = timed(work, req)
            if i:
                samples["loopback" if online else "offline"].append(row)
        with simulated_model(stop=True) as (config, sent, cancel, closed):
            start_outputs = set(work.outputs().iterdir())
            try:
                run_design(work, req, config=config, consent=True, cancelled=cancel.is_set)
            except ValueError as exc:
                if "停止" not in str(exc):
                    raise
            else:
                raise RuntimeError("取消未生效")
            latency = round((perf_counter() - sent[0][0]) * 1000, 2)
            if len(sent) != 1 or set(work.outputs().iterdir()) != start_outputs:
                raise RuntimeError("中止后仍有后续调用或成果")
            if i:
                samples["cancel"].append({"latency_ms": latency, "client_disconnected": closed.wait(0.06)})
    if before != [checksum(p) for p in files]:
        raise RuntimeError("对照期间输入文件有变化")
    return {
        "synthetic": True,
        "python": sys.version.split()[0],
        "inputs_sha256": before,
        "unchanged": True,
        "external_calls": 0,
        "provider_billing": None,
        "server_delay_s": WAIT,
        "warmups_excluded": 1,
        "repeats": repeats,
        "samples": samples,
        "medians": {
            key: {k: median(r[k] for r in rows) for k in rows[0] if type(rows[0][k]) in (float, int)}
            for key, rows in samples.items()
        },
    }


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / ".phase1-cache" / ("timing-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print(root.name, flush=True)
    report = run(create_example(root))
    (root / "result.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report["medians"], indent=2))
