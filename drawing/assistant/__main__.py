# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本机 CLI。默认不连接模型，不接受校样码或任意命令。"""

import argparse
import json
import sys
from pathlib import Path

from drawing.mcp.workspace import Workspace

from .demo import MATERIALS, REFERENCE, REQUEST, create_example
from .model import default_config
from .session import MODES, Request, run_design


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="通过本机 MCP 审查、补全或试画。仅查看所选文件的本机详情，默认不外发。"
    )
    parser.add_argument("--workspace", required=True, type=Path, help="本机专用项目目录")
    parser.add_argument("--mode", choices=MODES.keys(), default="draw")
    parser.add_argument("--source", default="")
    parser.add_argument("--materials", default="")
    parser.add_argument("--text", default="")
    parser.add_argument("--owner", default="")
    parser.add_argument("--without-knowledge", action="store_true", help="停用个人偏好和案例，仍核对项目规范")
    parser.add_argument("--allow-output", action="store_true")
    parser.add_argument("--allow-dwg", action="store_true")
    parser.add_argument("--demo", action="store_true", help="创建独立的虚构练习项目并试画")
    parser.add_argument("--use-model", action="store_true", help="使用当前环境配置的对话模型")
    parser.add_argument(
        "--consent", action="store_true", help="同意将本次要求、选定构件及实测摘要发往指定接口，可能计费"
    )
    parser.add_argument("--send-preview", action="store_true", help="另允许发送所选参考图片和图面缩略图")
    opts = parser.parse_args(argv)
    if opts.use_model != opts.consent or (opts.send_preview and not opts.use_model):
        parser.error("外部调用请同时指定 --use-model 和 --consent。图片另需 --send-preview。")
    if opts.demo and (not opts.allow_output or opts.source or opts.materials or opts.mode != "draw"):
        parser.error("练习需 --allow-output，不能混用其他附件或模式。")
    try:
        work = Workspace(opts.workspace, opts.allow_output, opts.allow_dwg, True)
        if opts.demo:
            root = create_example(work.root)
            print("练习目录", root.name, file=sys.stderr)
            work = Workspace(root, True, False, True)
            opts.source, opts.materials = REFERENCE, MATERIALS
            opts.text = opts.text or REQUEST
        req = Request(
            opts.text or MODES[opts.mode],
            opts.source,
            opts.materials,
            opts.mode,
            opts.owner,
            not opts.without_knowledge,
            opts.send_preview,
        )
        result = run_design(
            work, req, config=default_config() if opts.use_model else None, consent=opts.consent
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc)[:420])
    for name in ("preview", "reference_image"):
        if name in result:
            result[name].pop("data", None)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 2 if result["phase"] in {"待补充", "待复核"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
