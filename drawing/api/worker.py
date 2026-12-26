# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""耗时请求在一次性子进程处理。输入输出走请求私有目录，正常结束、超时和取消均由父进程清理。"""

from __future__ import annotations

import contextlib
import multiprocessing
import os
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from drawing.naming.offline import LocalModel
from drawing.naming.provider import ProviderError

from .protocol import dispatch
from .schema import MAX_RESULT, Invalid, decode, encode


def failure(code, message):
    return code, encode({"error": {"status": code, "message": message}})


def execute(route, payload, root, model=None):
    try:
        request = decode(payload)
        result = dispatch(route, request, root, model)
        return 200, encode(result)
    except ProviderError as exc:
        return failure(502, str(exc))
    except Invalid as exc:
        return failure(400, str(exc))
    except (ValueError, UnicodeError) as exc:
        # 保留可操作的校验提示，不向客户端回传本机临时目录或异常栈。
        reason = str(exc)[:450]
        if not reason or str(root).casefold() in reason.casefold() or ":\\" in reason or "://" in reason:
            reason = "文件内容或参数不符合要求，请在本机检查源文件。"
        return failure(422, reason)
    except (KeyError, TypeError, AttributeError, IndexError, OverflowError, ArithmeticError, RecursionError):
        return failure(422, "文件结构或参数类型不符合要求。")
    except MemoryError:
        return failure(413, "文件处理需要过多内存，请拆分后重试。")
    except OSError:
        return failure(422, "文件无法读取或写入，请检查格式和本机可用空间。")
    except Exception:
        return failure(500, "未能完成本次处理。请检查输入，或在桌面版查看具体原因。")


def _process(route, root, model):
    # PyInstaller 无控制台模式下标准流可能不存在。
    tempfile.tempdir = str(root)
    with (
        open(os.devnull, "w", encoding="utf8") as quiet,
        contextlib.redirect_stdout(quiet),
        contextlib.redirect_stderr(quiet),
    ):
        status, reply = execute(route, (root / "request.json").read_bytes(), root, model)
        (root / "response.json").write_bytes(reply)
        (root / "status").write_text(str(status), encoding="ascii")


def isolated(route, payload, model, cancel, timeout, workdir=None):
    context = multiprocessing.get_context("spawn")
    with tempfile.TemporaryDirectory(
        prefix="cad-request-", dir=workdir, ignore_cleanup_errors=True
    ) as directory:
        root = Path(directory)
        (root / "request.json").write_bytes(payload)
        stopping = None
        if isinstance(model, LocalModel):
            # 先给推理进程退出并清理文件的机会，再采用通用的超时回收。
            stopping = context.Event()
            model = replace(model, stop_event=stopping)
        child = context.Process(target=_process, args=(route, root, model), daemon=True)
        child.start()
        try:
            deadline = time.monotonic() + timeout
            while child.is_alive():
                if cancel.is_set():
                    return failure(503, "服务正在关闭。")
                if time.monotonic() >= deadline:
                    return failure(504, "处理已超时，请拆分文件后重试。")
                child.join(0.1)
            reply = root / "response.json"
            if (
                child.exitcode != 0
                or not (root / "status").is_file()
                or not reply.is_file()
                or reply.stat().st_size > MAX_RESULT
            ):
                return failure(500, "处理进程意外结束或返回内容过大。")
            return int((root / "status").read_text(encoding="ascii")), reply.read_bytes()
        finally:
            if stopping is not None and child.is_alive():
                stopping.set()
                child.join(3)
            if child.is_alive():
                child.terminate()
                child.join(2)
            if child.is_alive():
                child.kill()
                child.join()
            child.close()
