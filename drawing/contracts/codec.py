# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""无协议依赖的 JSON 编解码与字段校验。Invalid 为跨入口共享的异常类型。"""

from __future__ import annotations

import json
import math
import re

from .formats import MAX_RESULT


class Invalid(ValueError):
    """调用方可更正的请求字段错误。"""


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Invalid("JSON 存在重复字段。")
        out[k] = v
    return out


def _invalid_number(_):
    raise Invalid("数字必须为有限值。")


def decode(payload: bytes):
    try:
        result = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid_number)
        if not isinstance(result, dict):
            raise Invalid("请提交 JSON 对象。")
        return result
    except Invalid:
        raise
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Invalid("请提交有效的 UTF-8 JSON 对象。") from exc


def encode(obj):
    result = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(result) > MAX_RESULT:
        raise Invalid("返回结果超过 64 MiB，请分批处理或使用本地 Python 接口。")
    return result


def check(obj, allowed, required=(), name="请求"):
    if not isinstance(obj, dict) or set(obj) - set(allowed) or set(required) - set(obj):
        raise Invalid(f"{name}字段不完整或含额外字段，请核对接口说明。")


def flag(obj, key, default=False):
    value = obj.get(key, default)
    if not isinstance(value, bool):
        raise Invalid(f"{key} 只接受 true 或 false。")
    return value


def string(value, label="文字", limit=500):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]", value)
    ):
        raise Invalid(f"{label}应为不含控制字符且不超过 {limit} 字的文本。")
    return value


def numeric(v):
    return type(v) in (int, float) and abs(v) <= 1e12 and math.isfinite(v)


def edits(obj, *, required=False):
    approved = obj.get("changes", {})
    key = obj.get("document_id")
    if (
        not isinstance(approved, dict)
        or len(approved) > 50000
        or (required and not approved)
        or bool(approved) != ("document_id" in obj)
    ):
        raise Invalid("请同时提交 document_id 与非空的 changes 行号名称表。")
    if approved:
        if not isinstance(key, str) or re.fullmatch("[a-f0-9]{64}", key) is None:
            raise Invalid("请使用最近一次预览的 document_id。")
        for value in approved.values():
            string(value, "部件名称", 80)
    return key, approved
