# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本机 JSON 接口的数据边界。不接收客户端提供的本机路径或模型地址。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import re
from dataclasses import fields
from pathlib import Path

from desktop_models import Project
from drawing.scans.types import SCAN_SUFFIXES, ScanSettings

MIB = 1024 * 1024
MAX_FILE = 32 * MIB
MAX_BODY = 48 * MIB
MAX_RESULT = 64 * MIB
TABLE = {".csv", ".xlsx"}
SOURCE = TABLE | {".dxf", ".dwg"} | SCAN_SUFFIXES
REFERENCES = TABLE | {".dxf", ".dwg"}
CABINET = REFERENCES | {".json"}
RESERVED = re.compile(r"^(?:CON|AUX|NUL|PRN|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])(?:\s*\.|$)", re.I)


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


def save_file(folder: Path, obj, suffixes=SOURCE, *, role="source", max_size=MAX_FILE):
    check(obj, {"filename", "data"}, {"filename", "data"}, "文件")
    name = string(obj["filename"], "文件名", 120)
    if (
        not name
        or name.strip() != name
        or name.startswith(".")
        or RESERVED.match(name)
        or re.search(r'[\\/:*?"<>|\r\n\t]', name)
        or Path(name).suffix.lower() not in suffixes
    ):
        raise Invalid("文件名只允许含扩展名的普通文件名，请勿包含路径或使用不支持的格式。")
    if Path(name).suffix.lower() == ".dwg" and os.getenv("CAD_EXPORT_API_DWG") != "1":
        raise Invalid("HTTP 接口未启用 DWG。仅对可信图纸使用 --allow-dwg 或先转为 DXF。")
    raw = obj["data"]
    if not isinstance(raw, str) or len(raw) > 4 * ((max_size + 2) // 3):
        raise Invalid("文件超限，请拆分后上传或使用本地 Python 接口。")
    try:
        data = base64.b64decode(raw, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise Invalid("文件内容必须为标准 Base64。") from exc
    if not 0 < len(data) <= max_size:
        raise Invalid("文件为空或超过单文件限制。")
    parent = folder / role
    parent.mkdir()
    target = parent / name
    with target.open("xb") as handle:
        handle.write(data)
    return target


def output_file(path: Path):
    if path.stat().st_size > MAX_FILE:
        raise Invalid("输出文件超过 32 MiB，请使用本地 Python 接口。")
    data = path.read_bytes()
    return {
        "filename": path.name,
        "data": base64.b64encode(data).decode("ascii"),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def project_from(data, folder: Path):
    allowed = {f.name for f in fields(Project)} - {"save_csv"}
    check(data, allowed, name="project")
    opts = {"save_csv": False}
    for key, value in data.items():
        if key in {"layouts", "frame_layers", "part_layers"}:
            if not isinstance(value, list) or len(value) > 100:
                raise Invalid(f"{key} 应为最多 100 项的名称数组。")
            opts[key] = tuple(string(s, key, 200) for s in value)
        elif key == "prices":
            if not isinstance(value, dict) or not all(numeric(v) for v in value.values()):
                raise Invalid("prices 应为单位与数字组成的对象。")
            opts[key] = value
        elif key == "sheet_size":
            if not isinstance(value, list) or len(value) != 2 or not all(numeric(v) for v in value):
                raise Invalid("sheet_size 应为长宽两个数字的数组。")
            opts[key] = tuple(value)
        elif key == "scan":
            check(value, {f.name for f in fields(ScanSettings)}, name="scan")
            for k, v in value.items():
                if k == "rotation":
                    string(v, k, 5)
                elif k in ("tile", "pdf_text"):
                    flag(value, k)
                elif k == "threshold":
                    if not numeric(v):
                        raise Invalid("threshold 应为 0 至 1 之间的数字。")
                elif (k != "last" or v is not None) and type(v) is not int:
                    raise Invalid(f"{k} 应为整数。")
            opts[key] = ScanSettings(**value)
        elif key == "logo":
            opts[key] = str(
                save_file(folder, value, {".jpg", ".jpeg", ".png"}, role="logo", max_size=4 * MIB)
            )
        else:
            opts[key] = string(value, "project." + key, 1000 if key == "note" else 200)
    project = Project(**opts)
    project.validate()
    return project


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
