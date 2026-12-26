# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""客户版只接受本机软件保存的内部工作簿。HTTP 不接受本机路径。"""

from __future__ import annotations

from drawing.offers.delivery import export_offer, preview_offer
from drawing.offers.model import IDENTITY_LIMITS

from .schema import MIB, Invalid, check, flag, output_file, save_file, string

FIELDS = {"file", "identity", "logo"}


def _inputs(data, root):
    path = save_file(root, data["file"], {".xlsx"})
    identity = data.get("identity", {})
    check(identity, IDENTITY_LIMITS, name="identity")
    options = {"identity": {k: string(v, k, IDENTITY_LIMITS[k]) for k, v in identity.items()}}
    if "logo" in data:
        options["logo"] = save_file(
            root, data["logo"], {".png", ".jpg", ".jpeg"}, role="logo", max_size=4 * MIB
        )
    return path, options


def preview(data, root):
    check(data, FIELDS, {"file"})
    source, options = _inputs(data, root)
    return preview_offer(source, **options)


def export(data, root):
    required = {"offer_id", "confirmed", "format"}
    check(data, FIELDS | required, {"file"} | required)
    if not flag(data, "confirmed"):
        raise Invalid("请先核对产品、金额、抬头和未计入数量。")
    kind = data["format"]
    if kind not in ("xlsx", "pdf"):
        raise Invalid("format 仅支持 xlsx 或 pdf。")
    key = string(data["offer_id"], "offer_id", 64)
    if len(key) != 64:
        raise Invalid("请先预览客户报价。")
    source, options = _inputs(data, root)
    path = export_offer(source, root / f"客户报价单.{kind}", offer_id=key, confirmed=True, **options)
    return {"offer_id": key, "file": output_file(path)}
