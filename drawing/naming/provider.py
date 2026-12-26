# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可选对话模型适配器。只接受明确调用，模型只能返回行 ID、词表中的名称与可选分值。"""

from __future__ import annotations

import json
import math
import re

from drawing.ai_transport import Config, ProviderError, completion_json, post_json

from .terms import ALLOWED_HINTS, TERMS, safe_hints
from .types import Item, Suggestion

MAX_REQUESTS = 100
PROMPT = (
    "你负责为家具板件补名称。每一行都必须输出。优先采用 hints 中的部件词。根据尺寸(mm)和关键词(hints)，"
    "把每个 id 的 name 填上白名单中最适合的一个中文名称。不能判断则 name 留空。"
    "不要复制参考示例，不要修改 id。仅输出 JSON 对象。"
)


def safe_rows(items: list[Item]) -> list[dict]:
    """行 ID 由解析器生成。未受信任的字段均不能作为模型提示或响应写入。"""
    result = []
    for item in items:
        if not item.missing:
            continue
        result.append(
            {
                "id": item.key,
                "mm": list(item.sizes),
                "qty": item.quantity,
                "hints": safe_hints(item.raw, item.notes, item.layer, item.material),
            }
        )
    validate_rows(result)
    return result


def validate_rows(rows):
    """请求发出前再核对一次预览字段，不信任自行构造的请求。"""
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "mm", "qty", "hints"}:
            raise ProviderError("请求仅允许行号、三项尺寸、数量和预设提示词。")
        key = row["id"]
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"S[1-9][0-9]{0,3}R[1-9][0-9]{0,7}", key)
            or key in ids
        ):
            raise ProviderError("待补名的行号无效或重复。")
        ids.add(key)
        if not isinstance(row["mm"], list) or len(row["mm"]) != 3:
            raise ProviderError("请使用长、宽、厚三项尺寸，未知项留空。")
        for value in (*row["mm"], row["qty"]):
            if value is not None and (type(value) not in (int, float) or not 0 < value <= 1e8):
                raise ProviderError("尺寸或数量不符合请求格式。")
        hints = row["hints"]
        if (
            not isinstance(hints, list)
            or len(hints) > 12
            or any(not isinstance(v, str) or v not in ALLOWED_HINTS for v in hints)
        ):
            raise ProviderError("只允许预设的板件和工艺提示词。")


def make_body(rows, model, structured=False):
    template = {"names": [{"id": r["id"], "name": ""} for r in rows]}
    content = (
        "名称词表 "
        + "、".join(TERMS)
        + "\n输入表 "
        + json.dumps(rows, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + f"\n将以下结构补全，输出全部 {len(rows)} 行\n"
        + json.dumps(template, ensure_ascii=False, separators=(",", ":"))
    )
    body = {
        "model": model,
        "temperature": 0,
        "stream": False,
        "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": content}],
    }
    if structured:
        record = {
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "name"],
            "properties": {
                "id": {"type": "string", "enum": [r["id"] for r in rows]},
                "name": {"type": "string", "enum": ["", *TERMS]},
            },
        }
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["names"],
            "properties": {
                "names": {"type": "array", "minItems": len(rows), "maxItems": len(rows), "items": record}
            },
        }
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "naming", "strict": True, "schema": schema},
        }
    return body


def _content(payload):
    data = completion_json(payload)
    if set(data) != {"names"} or not isinstance(data["names"], list):
        raise ProviderError("AI 返回格式异常。已丢弃本批结果，原表未改变。")
    return data["names"]


def parse_response(payload, requested_ids: set[str]) -> dict[str, Suggestion]:
    result = {}
    seen = set()
    for row in _content(payload):
        if (
            not isinstance(row, dict)
            or not {"id", "name"} <= row.keys()
            or row.keys() - {"id", "name", "confidence"}
        ):
            raise ProviderError("AI 返回了未经允许的字段。")
        key = row["id"]
        name = row["name"]
        confidence = row.get("confidence", 0.0)
        if not isinstance(key, str) or key not in requested_ids or key in seen:
            raise ProviderError("AI 返回的行号重复或超出本次范围。")
        seen.add(key)
        if name == "" or name is None:
            continue
        if not isinstance(name, str) or name not in TERMS:
            raise ProviderError("AI 给出的名称不在预设的板件词表内。")
        if type(confidence) not in (int, float) or not 0 <= confidence <= 1 or not math.isfinite(confidence):
            raise ProviderError("AI 返回的置信度无效。")
        result[key] = Suggestion(
            key, name, round(confidence, 4), "AI 建议", "请对照原始标注判断名称，模型自评分不代表准确率。"
        )
    if seen != requested_ids:
        raise ProviderError("AI 返回的行号不完整，请减小每批行数后再试。")
    return result


def _post(config: Config, rows):
    payload = post_json(config, make_body(rows, config.model, config.structured))
    results = parse_response(payload, {r["id"] for r in rows})
    for item in rows:
        guess = results.get(item["id"])
        if not guess:
            continue
        labels = set(item["hints"]) & TERMS.keys()
        # 模型不能用与原有部件词矛盾的建议替代原文，工艺上也需满足基本用途。
        conflict = labels and not any(x.endswith(guess.name) or guess.name.endswith(x) for x in labels)
        if conflict or ("铰链" in item["hints"] and not labels and guess.name != "门板"):
            del results[item["id"]]
    return results


def request_names(config: Config, items: list[Item]) -> dict[str, Suggestion]:
    return request_prepared(config, safe_rows(items))


def request_prepared(config: Config, rows: list[dict]) -> dict[str, Suggestion]:
    """每批只发送一次。任一批结构异常，调用方不会收到不完整的结果集。"""
    config.endpoint()
    if len(rows) > MAX_REQUESTS * config.batch:
        raise ProviderError("所选行过多，请缩小范围后再试。")
    validate_rows(rows)
    result = {}
    for i in range(0, len(rows), config.batch):
        result.update(_post(config, rows[i : i + config.batch]))
    return result
