# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""一轮设计对话。真实 MCP 客户端与受限模型共用同一套本机校验和写出路径。"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path

import mcp

from drawing.ai_transport import Config, ProviderError
from drawing.mcp.server import create_server
from drawing.mcp.workspace import Workspace
from drawing.millwork.inspection import MAX_CUTS
from drawing.millwork.interview import _lines, _schema, instruction, numbered_text
from drawing.scans.types import SCAN_SUFFIXES
from drawing.sketch.operations import CREATE

from .model import Model, function

MODES = {"draw": "自主绘制", "review": "审查", "complete": "补全"}
PAGE_SIZE = 80
MAX_RECHECK_PAGES = (MAX_CUTS + PAGE_SIZE - 1) // PAGE_SIZE
_CAPTIONS = {
    "preview_design_sources": "合并图纸、材料和本次要求",
    "preview_brief_text": "整理需求与缺项",
    "draw_design_sample": "试画并核对板件与标注",
    "recheck_design_sample": "按原始资料独立复查",
    "review_drawing": "检查图纸对象和标注",
    "complete_drawing": "补齐可实测的标注",
    "sketch_actions": "核对可用绘图操作",
    "draw_sketch": "生成独立草图",
    "preview_drawing": "生成图面预览",
    "preview_reference_image": "读取参考画面",
    "cad_status": "检查工作区权限",
}
QUESTION = function(
    "ask_user",
    "缺关键资料或设计依据时，向用户提出具体问题。",
    question={"type": "string", "minLength": 1, "maxLength": 400},
)
AUDIT = function(
    "record_review",
    "仅记录本轮独立审查意见。无法核验或存在冲突选 hold。",
    decision={"type": "string", "enum": ["reviewed", "hold"]},
    note={"type": "string", "minLength": 1, "maxLength": 500},
)
_OPS = {
    "type": "array",
    "minItems": 1,
    "maxItems": 100,
    "items": {
        "type": "object",
        "required": ["op"],
        "properties": {"op": {"type": "string", "enum": list(CREATE)}},
    },
}


@dataclass(frozen=True)
class Request:
    text: str
    source: str = ""
    materials: str = ""
    mode: str = "draw"
    owner: str = ""
    use_knowledge: bool = True
    send_preview: bool = False

    def validate(self):
        if (
            self.mode not in MODES
            or type(self.use_knowledge) is not bool
            or type(self.send_preview) is not bool
        ):
            raise ValueError("请选择有效的工作模式和资料范围。")
        _lines(self.text)
        if self.materials and not self.source:
            raise ValueError("请同时选择参考图。")
        if self.mode != "draw" and not self.source:
            raise ValueError("请先选一张要审查或补全的图纸。")
        if self.mode == "complete" and (self.materials or Path(self.source).suffix.lower() in SCAN_SUFFIXES):
            raise ValueError("补全只处理已有的 DXF 草图。请移除材料清单，或切换到自主绘制。")
        if self.owner and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,14}", self.owner):
            raise ValueError("请核对试画构件编号。")


def _summary(info):
    """模型不接收路径、作业目录、整份需求书、知识来源或客户抬头。"""
    return {
        k: info[k]
        for k in (
            "entities",
            "types",
            "insunits",
            "dimensions",
            "errors",
            "additions",
            "issues",
            "issue_count",
            "unchecked_types",
            "parts",
            "scope",
        )
        if k in info
    }


def _plain_ops(text):
    size = r"(\d+(?:\.\d{1,3})?)"
    rect = re.fullmatch(
        rf"(?:请)?(?:画|绘制)?(?:一个)?(?:矩形|方框)\s*(?:宽)?{size}\s*(?:[×*xX乘]|，?高)\s*{size}(?:毫米|mm)?[。]?",
        text.strip(),
    )
    if rect:
        return [{"op": "rectangle", "start": [0, 0], "end": [float(rect[1]), float(rect[2])]}]
    circle = re.fullmatch(
        rf"(?:请)?(?:画|绘制)?(?:一个)?(?:半径|R)\s*{size}(?:毫米|mm)?的?圆[。]?", text.strip()
    )
    if circle:
        return [{"op": "circle", "center": [0, 0], "radius": float(circle[1])}]
    return None


class Session:
    def __init__(self, workspace, request, model, progress, cancelled):
        self.workspace = workspace
        self.request = request
        self.model = model
        self.progress = progress
        self.cancelled = cancelled
        self.trace = []
        self.result = {"mode": request.mode, "events": self.trace, "phase": "待补充", "message": ""}
        self.client = None

    def step(self, message):
        if self.cancelled():
            raise ValueError("本轮已停止。已生成的独立副本仍保留。")
        self.progress(message)

    async def call(self, name, **args):
        # 每页均由本机锁定试画和版本，模型不能控制页码或借分页增加其调用额度。
        pages = self.trace.count("recheck_design_sample")
        if (
            name not in _CAPTIONS
            or len(self.trace) - pages >= 24
            or name == "recheck_design_sample"
            and pages >= MAX_RECHECK_PAGES
        ):
            raise ValueError("本轮工具调用超出许可范围。")
        self.step(_CAPTIONS[name])
        reply = await self.client.call_tool(name, args)
        if reply.is_error:
            detail = getattr(reply.content[0], "text", "") if reply.content else ""
            raise ValueError(
                detail[:420].replace(str(self.workspace.root), "工作区") or "请检查资料和工作区权限。"
            )
        data = reply.structured_content
        if not isinstance(data, dict):
            raise ValueError("工具未返回可核对的结果。")
        self.trace.append(name)
        return data

    async def ask(self, prompt, data, tools, image=None):
        self.step("请模型核对本次资料" if tools != [AUDIT] else "请模型独立审查实测结果")
        task = asyncio.create_task(self.model.invoke_async(prompt, data, tools, image=image))
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=0.06)
                if self.cancelled():
                    raise ValueError("本轮已停止。已生成的独立副本仍保留。")
            return task.result()
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def stop_for(self, question):
        self.result.update(phase="待补充", message=question, questions=[question])

    async def render(self, source, digest):
        try:
            self.result["preview"] = await self.call("preview_drawing", source=source, source_sha256=digest)
        except ValueError:
            if self.cancelled():
                raise
            self.result["preview_warning"] = "本次没有可用的二维预览，请用 CAD 打开图纸查看。"

    async def independent(self, evidence):
        if not self.model:
            return
        preview = self.result.get("preview") if self.request.send_preview else None
        _, opinion = await self.ask(
            "你没有参加设计，独立核对当前请求、公式和几何。说明发现、局限和需要人工确认的内容。"
            "对局部试画，独立核算指定板号、数量、公式尺寸与实测尺寸。sample_codes 中重复项代表多件。"
            "柜体采用左右侧板包顶底板，前留量 front 为有门时板厚加门缝，无门为零。"
            "body_depth 为总深扣除前留量和背厚。样件范围以列出的板号为准，未画的门扇开向留给整套验收。"
            "尺寸不符、试样证据不全或存在实质矛盾须 hold。独立说明样件以外和生产前的待核事项。"
            "未展示整套不算样件缺失，复核意见不得批准生产。",
            {"request": self.request.text, "evidence": evidence},
            [AUDIT],
            preview,
        )
        self.result["opinion"] = opinion
        if opinion["decision"] == "hold":
            self.result.update(phase="待复核", message="模型提出了待核事项，请先对照图纸检查。")

    async def design(self):
        req = self.request
        args = dict(
            reference=req.source, materials=req.materials, text=req.text, use_knowledge=req.use_knowledge
        )
        visual = None
        if Path(req.source).suffix.lower() in SCAN_SUFFIXES:
            visual = await self.call("preview_reference_image", reference=req.source)
            self.result["reference_image"] = visual
        if self.model:
            fields = _schema()["properties"]["items"]
            tool = function(
                "preview_design_sources",
                "使用锁定的原话、图和清单，核实有证据的候选字段。",
                items=fields,
                appearance={"type": "string", "maxLength": 320},
            )
            _, candidate = await self.ask(
                instruction().replace("只输出 JSON 对象", "通过工具返回 items")
                + "只从编号原话提取字段。按图、按清单或沿用习惯属于来源指示，不能作为材质、备注等字段值。"
                "没有明确对象编号时，不猜对象或分组，交由本机结合图中编号解析，items 可为空。"
                "appearance 仅描述已提供画面的造型、色彩与分格；未提供画面则留空。",
                {"lines": numbered_text(req.text)},
                [tool],
                visual if req.send_preview else None,
            )
            if candidate["items"]:
                args["items"] = candidate["items"]
            if visual and req.send_preview and candidate["appearance"].strip():
                self.result["appearance"] = candidate["appearance"]
        info = await self.call("preview_design_sources", **args)
        if visual and visual["source_sha256"] != info["inputs"]["reference"]["sha256"]:
            raise ValueError("参考图已变化，请重新预览。")
        self.result["design"] = info
        check = info["check"]
        if not check["ready_for_sample"]:
            questions = [q["ask"] for q in check["next_questions"] if q["level"] != "提示"]
            conflicts = [issue["message"] for issue in check["issues"] if issue["level"] in {"冲突", "待核"}]
            self.result.update(
                message="请核对以下内容，再继续出图。",
                questions=list(dict.fromkeys(conflicts + questions))[:8],
            )
            return
        if req.mode == "review":
            self.result.update(phase="已审查", message="已核对参考资料、用料和几何约束。原图未改动。")
            if not visual:
                digest = info["inputs"]["reference"]["sha256"]
                self.result["review"] = await self.call(
                    "review_drawing", source=req.source, source_sha256=digest
                )
                review = self.result["review"]
                if review["errors"] or not review.get("parts", {}).get("matches", True):
                    self.result.update(phase="待复核", message="资料已核对，图纸仍有异常，请查看审查明细。")
                await self.render(req.source, digest)
            await self.independent(
                {
                    "components": check["components"],
                    "warnings": check["issues"][:10],
                    "drawing": _summary(self.result.get("review", {})),
                }
            )
            return
        owners = [row["id"] for row in check["components"]]
        if req.owner:
            if req.owner.upper() not in owners:
                return self.stop_for("试画编号需要从这些构件中选择。" + "、".join(owners))
            owner = req.owner.upper()
        elif len(owners) != 1:
            return self.stop_for("想先核对哪个构件？可试画 " + "、".join(owners) + "。")
        else:
            owner = owners[0]
        if self.model:
            choice, params = await self.ask(
                "本次仅决定能否生成局部几何校样，不能生产或批准。selected 是图纸、清单、已确认偏好和原话合并的结果。"
                "sample_codes 列出试画板号，空值表示试画所选构件。请区分试画范围和整套下料。"
                "如果样件本身有尺寸矛盾或缺少关键依据，调用 ask_user。资料齐全时可局部试画，"
                "范围外板件的备料及生产前复尺提示须保留给人工审查，不据此代选工艺。",
                {
                    "request": req.text,
                    "owner": owner,
                    "components": check["components"],
                    "sample_codes": check.get("sample_codes"),
                    "selected": [
                        {k: v for k, v in r.items() if k not in ("notes", "customer")}
                        for s in ("cabinets", "cladding", "casings")
                        for r in (info.get("draft") or {}).get(s, [])
                        if r.get("id") == owner
                    ],
                    "warnings": check["issues"][:10],
                },
                [function("draw_design_sample", "按已核对的资料试画并复测，不能批准整套图。"), QUESTION],
            )
            if choice == "ask_user":
                return self.stop_for(params["question"])
        args["design_id"] = info["design_id"]
        job = await self.call("draw_design_sample", **args, owner=owner)
        self.result.update(job=job, phase="待复核")
        verified = await self.call("recheck_design_sample", **args, sample=job["folder"], limit=PAGE_SIZE)
        while verified["more"]:
            page = await self.call(
                "recheck_design_sample",
                **args,
                sample=job["folder"],
                offset=len(verified["parts"]),
                limit=PAGE_SIZE,
            )
            if (
                page["verification"]["sha256"] != verified["verification"]["sha256"]
                or not page["parts"]
                or page["offset"] != len(verified["parts"])
                or page["total"] != verified["total"]
            ):
                raise ValueError("复核分页版本不一致。")
            verified["parts"].extend(page["parts"])
            verified["more"] = page["more"]
        if (
            not verified["verification"]["matches"]
            or verified["verification"]["sha256"] != job["verification"]["sha256"]
            or len(verified["parts"]) != verified["total"]
        ):
            raise ValueError("试画与复查版本不一致，不能提交。")
        self.result.update(
            sample=verified,
            phase="待确认",
            message=f"已试画 {owner}，复测了 {job['count']} 件。请查看校样，确认后再出整套图。",
        )
        await self.render(job["folder"], verified["verification"]["sha256"])
        # Send only geometric inputs already used for this component. The
        # reviewer must be able to recompute sizes without the design chat.
        geometry = {}
        for row in (info.get("draft") or {}).get("cabinets", []):
            if row.get("id") == owner:
                from drawing.cabinet.layout import Design

                params = {k: row[k] for k in Design.__dataclass_fields__ if k != "group"}
                cabinet = Design(group=owner, **params)
                geometry = dict(params, front=cabinet.front, body_depth=cabinet.body_depth)
                break
        await self.independent(
            {
                "scope": "局部试画",
                "cabinet_mm": geometry,
                "parts": verified["parts"],
                "sample_codes": check.get("sample_codes"),
                "dxf": {
                    key: verified["verification"][key]
                    for key in ("dimensions", "missing_dimensions", "measured_pieces", "tolerance_mm")
                },
                "owner": owner,
                "unit": "mm",
            }
        )

    async def drawing(self):
        req = self.request
        source, digest, info = req.source, "", None
        if source:
            info = await self.call("review_drawing", source=source)
            digest = info["source_sha256"]
            self.result["review"] = info
            if req.mode == "review" or info["errors"] or info["managed"] or source.lower().endswith(".dwg"):
                await self.render(source, digest)
                blocked = info["errors"] or not info.get("parts", {}).get("matches", True)
                self.result.update(
                    phase="待复核" if blocked else "已审查",
                    message=f"核对了 {info['entities']} 个图元，发现 {info['issue_count']} 处需留意。原图未改动。",
                )
                if req.mode != "review":
                    self.result["message"] += " 专业图纸请配合材料清单重新出图，DWG 请先另存 DXF。"
                await self.independent(_summary(info))
                return
        ops = _plain_ops(req.text) if not source else None
        complete = req.mode == "complete"
        if source and not complete and not self.model:
            await self.render(source, digest)
            self.stop_for("已读取原图。添加新图形需要启用模型。只需补齐矩形尺寸时，请切换到补全模式。")
            return
        if self.model and (not complete or info["additions"]):
            permitted = [QUESTION]
            guide = {}
            if complete:
                permitted.append(function("complete_drawing", "按几何补齐缺失的矩形标注。"))
            else:
                guide = await self.call("sketch_actions")
                guide = {key: guide[key] for key in ("unit", "plane", "coordinate_limit", "create")}
                guide["max_actions"] = _OPS["maxItems"]
                permitted.append(
                    function("draw_sketch", "只添加明确提出的图形，未给关键尺寸时追问。", operations=_OPS)
                )
            image = None
            if source and req.send_preview:
                await self.render(source, digest)
                image = self.result.pop("preview", None)
            action, args = await self.ask(
                "按图纸检查结果决定如何处理。已有图只能添加，禁止修改或删除。"
                "木作生产图必须通过需求与材料清单流程，不得在此伪造木作成品。",
                {
                    "request": req.text,
                    "mode": MODES[req.mode],
                    "guide": guide,
                    "review": _summary(info or {}),
                },
                permitted,
                image,
            )
            if action == "ask_user":
                return self.stop_for(args["question"])
            if action != ("complete_drawing" if complete else "draw_sketch"):
                raise ProviderError("本次操作不在所选模式的授权范围内。")
            ops = args.get("operations")
            if ops and any(op["op"] not in CREATE for op in ops):
                raise ProviderError("对话模式只允许添加新图元。未执行模型提出的编辑。")
        if ops:
            job = await self.call("draw_sketch", operations=ops, source=source, source_sha256=digest)
            self.result.update(job=job, phase="待复核")
            source, digest = job["folder"], job["source_sha256"]
            info = await self.call("review_drawing", source=source, source_sha256=digest)
        if info is None:
            brief = await self.call("preview_brief_text", text=req.text)
            self.result["brief"] = brief
            self.result.update(
                message="请添加参考图和材料清单，或补充木作需求。简单草图可输入“画矩形 800×600”。",
                questions=[q["ask"] for q in brief["check"]["next_questions"] if q["level"] != "提示"],
            )
            return
        self.result["first_review"] = info
        if info["additions"] and (complete or not req.source):
            if "job" in self.result:
                self.result["initial_job"] = self.result["job"]
            job = await self.call("complete_drawing", source=source, source_sha256=digest)
            self.result.update(job=job, phase="待复核")
            source, digest = job["folder"], job["source_sha256"]
            info = await self.call("review_drawing", source=source, source_sha256=digest)
        self.result["review"] = info
        await self.render(source, digest)
        if "job" in self.result:
            self.result.update(
                phase="待复核" if info["errors"] else "草图待核对",
                message=f"已另存草图并复查，图中有 {info['dimensions']} 处尺寸标注。请核对布局与用途。",
            )
        else:
            self.result.update(phase="已审查", message="未发现可直接补齐的矩形标注，原图保持不变。")
        await self.independent(_summary(info))

    async def run(self):
        req = self.request
        req.validate()
        if not self.workspace.share_details:
            raise ValueError("设计对话需要允许查看本次所选图纸的详情。")
        if req.mode != "review" and not self.workspace.allow_output:
            raise ValueError("此工作区仅允许审查。")
        if self.model and self.model.consent is not True:
            raise ProviderError("请先同意本次资料发送。")
        failure = None
        async with mcp.Client(create_server(self.workspace), read_timeout_seconds=420) as client:
            self.client = client
            try:
                await self.call("cad_status")
                if req.materials:
                    await self.design()
                elif Path(req.source).suffix.lower() in SCAN_SUFFIXES:
                    view = await self.call("preview_reference_image", reference=req.source)
                    self.result["reference_image"] = view
                    self.stop_for("参考画面已读入。请添加按构件编号填写的材料清单，并说明现场尺寸。")
                    if self.model and req.send_preview:
                        _, opinion = await self.ask(
                            "描述画面可见的分格、色彩及结构，列出仍需核对的条件。",
                            {"request": req.text},
                            [AUDIT],
                            view,
                        )
                        self.result["opinion"] = opinion
                else:
                    await self.drawing()
            except (ValueError, OSError) as exc:
                if isinstance(exc, OSError):
                    exc = ValueError("服务超时或文件暂时不可用，请检查连接和本机目录后重试。")
                if "job" not in self.result:
                    failure = exc
                else:
                    detail = str(exc).replace(str(self.workspace.root), "工作区")[:300]
                    self.result.update(phase="待复核", message=f"副本已保留，尚未通过本轮复查。{detail}")
        # 先正常关闭 SDK 的任务组，避免将可操作的业务提示包进 ExceptionGroup。
        if failure is not None:
            raise failure
        self.result["model"] = self.model.stats() if self.model else None
        return self.result


def run_design(
    workspace: Workspace,
    request: Request,
    *,
    config: Config | None = None,
    consent=False,
    progress=lambda _: None,
    cancelled=lambda: False,
):
    """由桌面工作线程或本机脚本调用。config=None 时全程离线。"""
    model = Model(config, consent=consent) if config else None
    return asyncio.run(Session(workspace, request, model, progress, cancelled).run())
