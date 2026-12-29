# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""本机 JSON 接口的数据边界。不接收客户端提供的本机路径或模型地址。"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
from pathlib import Path

from drawing.contracts.codec import Invalid, check, decode, edits, encode, flag, numeric, string
from drawing.contracts.formats import (
    CABINET,
    MAX_BODY,
    MAX_FILE,
    MAX_RESULT,
    MIB,
    REFERENCES,
    RESERVED,
    SOURCE,
    TABLE,
)
from drawing.contracts.project import project_from as _project_from

__all__ = [
    "CABINET",
    "MAX_BODY",
    "MAX_FILE",
    "MAX_RESULT",
    "MIB",
    "REFERENCES",
    "RESERVED",
    "SOURCE",
    "TABLE",
    "Invalid",
    "check",
    "decode",
    "edits",
    "encode",
    "flag",
    "numeric",
    "output_file",
    "project_from",
    "save_file",
    "save_logo",
    "string",
]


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


def save_logo(folder: Path, value):
    return save_file(folder, value, {".jpg", ".jpeg", ".png"}, role="logo", max_size=4 * MIB)


_save_logo = save_logo


def project_from(data, folder: Path):
    return _project_from(data, folder, save_logo=save_logo)
