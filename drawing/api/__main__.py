# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""python -m drawing.api --port 8765。命令行令牌由环境变量提供，不经参数或日志传递。"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import sys

from drawing.naming.offline import LocalModel
from drawing.naming.provider import Config

from .server import DEFAULT_PORT, Service


def serve(argv=None):
    parser = argparse.ArgumentParser(description="图纸出表本机服务，仅监听 127.0.0.1。")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--timeout", type=int, default=300, help="单次请求处理秒数，最大 1800。")
    parser.add_argument(
        "--allow-dwg", action="store_true", help="允许可信 DWG 通过安装的本机 CAD 转换器读取。"
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--offline-ai", action="store_true", help="允许在本机 CPU 用已准备的离线包补名。")
    modes.add_argument("--allow-ai", action="store_true", help="允许单独提交已确认的模型建议请求。")
    args = parser.parse_args(argv)
    if args.allow_dwg:
        os.environ["CAD_EXPORT_API_DWG"] = "1"
    token = os.getenv("CAD_EXPORT_API_TOKEN")
    if not token:
        if sys.stderr:
            print("请先设置 CAD_EXPORT_API_TOKEN，至少 24 个 URL 安全字符。", file=sys.stderr)
        return 2
    try:
        ai = Config.environment() if args.allow_ai else None
        if args.offline_ai:
            ai = LocalModel.environment()
        with Service(args.port, token=token, model=ai, timeout=args.timeout) as service:
            if sys.stdout:
                print(f"本机接口已启动 {service.url} ，Ctrl+C 关闭。", flush=True)
            while service.running:
                service.thread.join(0.25)
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError) as exc:
        if sys.stderr:
            print(f"无法启动本机接口。{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(serve())
