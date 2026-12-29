# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""人工校样入口和整套交付复测。本模块不持有模型配置，也不向模型发送确认信息。"""

from __future__ import annotations

import asyncio
import re

import mcp

from drawing.mcp.server import create_server
from drawing.mcp.workspace import Workspace


async def _approve(workspace, args, progress):
    failure, result = None, None
    async with mcp.Client(create_server(workspace), read_timeout_seconds=900) as client:

        async def invoke(name, **params):
            reply = await client.call_tool(name, params)
            if reply.is_error:
                text = getattr(reply.content[0], "text", "") if reply.content else ""
                raise ValueError(text.replace(args["user_code"], "已隐藏")[:340] or "本次核验未通过。")
            return reply.structured_content

        try:
            progress("核对本人校样信息，生成整套 DXF 和 DWG")
            job = await invoke("approve_and_draw", **args)
            result = {"job": job, "phase": "待复核", "events": ["approve_and_draw"]}
            progress("重新打开 DWG，独立核对件数、板号、三维实体与标注")
            audit = await invoke("measure_dwg", job=job["folder"], differences_only=True, limit=40)
            result.update(audit=audit)
            result["events"].append("measure_dwg")
            checked = (
                audit["summary"] == job["verification"]
                and audit["summary"]["两路一致"]
                and not audit["error_count"]
                and not audit["total"]
                and audit["summary"]["DWG件数"] == job["count"]
            )
            if checked:
                result.update(
                    phase="整套已复测",
                    message=f"已另存整套图并重新打开 DWG，核对了 {job['count']} 件。请复核工艺与现场尺寸。",
                )
            else:
                result.update(message="本轮复测有差异，请在交叉核验表中逐项检查。")
        except ValueError as exc:
            if result is None:
                failure = exc
            else:
                result.update(message="已另存整套图，复测尚未完成。" + str(exc))
    if failure:
        raise failure
    return result


def approve_design(
    workspace: Workspace, sample, brief_id, *, reviewer, code, confirmed, progress=lambda _: None
):
    """只接受用户本人针对本次试画提供的确认。禁止加入自动对话的工具白名单。"""
    if not workspace.allow_output or not workspace.allow_dwg or not workspace.share_details:
        raise ValueError("正式出图需要允许本机查看资料、新建成果和调用 AutoCAD。")
    if confirmed is not True or not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("请本人核对校样，填写确认人并明确确认。")
    digits = re.sub(r"[ -]", "", code) if isinstance(code, str) else ""
    if not re.fullmatch(r"\d{8}", digits, re.ASCII):
        raise ValueError("请填写校样末页的八位确认码。")
    args = dict(sample=sample, brief_id=brief_id, reviewer=reviewer, user_code=digits, confirmed=True)
    return asyncio.run(_approve(workspace, args, progress))
