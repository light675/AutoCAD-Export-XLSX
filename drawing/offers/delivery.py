# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""在调用程序与文件渲染之间固定客户能看到的抬头、行项目及金额。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path

from .model import IDENTITY_LIMITS, Snapshot
from .reader import read_offer, verify_snapshot


def logo_bytes(path):
    """去掉元数据、按展示尺寸重采样。生成客户报价时必须单独指定图片。"""
    from PIL import Image

    from csv_to_quote_xlsx import prepare_logo

    with Image.open(path) as image:
        if image.format not in ("PNG", "JPEG") or image.width * image.height > 30_000_000:
            raise ValueError("仅支持 3000 万像素以内的 PNG 和 JPEG 公司标志。")
        image.verify()
    return prepare_logo(path, 144, 60).ref.getvalue()


def _prepare(source: Path, identity: dict | None, logo: Path | None):
    snapshot = read_offer(source)
    if identity is None:
        identity = {}
    if (
        not isinstance(identity, dict)
        or set(identity) - set(IDENTITY_LIMITS)
        or any(not isinstance(v, str) for v in identity.values())
    ):
        raise ValueError("客户抬头应为支持的文本字段。")
    data = replace(
        snapshot.offer.identity,
        **{key: v.strip() for key, v in identity.items()},
        logo=logo_bytes(logo) if logo else b"",
    )
    return replace(snapshot, offer=replace(snapshot.offer, identity=data))


def _preview(snapshot: Snapshot):
    offer = snapshot.offer
    logo = offer.identity.logo
    identity = asdict(offer.identity)
    del identity["logo"]
    result = {
        "identity": identity,
        "logo_sha256": hashlib.sha256(logo).hexdigest() if logo else None,
        "products": offer.products,
        "fees": offer.fees,
        "pending": snapshot.pending,
        "excluded": snapshot.excluded,
        "zero_amount": sum(item.amount == 0 for item in offer.items),
        "total": format(offer.total, ".2f"),
        "currency": "CNY",
        "items": [
            {
                "code": item.code,
                "name": item.name,
                "size_mm": item.size,
                "pieces": item.pieces,
                "unit": item.unit,
                "quantity": format(item.quantity, "f"),
                "price": format(item.price, "f"),
                "amount": format(item.amount, ".2f"),
                "fee": item.fee,
            }
            for item in offer.items
        ],
    }
    text = json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
    result["offer_id"] = hashlib.sha256((snapshot.digest + text).encode("utf8")).hexdigest()
    return result


def preview_offer(source: Path, *, identity: dict | None = None, logo: Path | None = None) -> dict:
    """按当前工作簿重算报价。金额、单价和计费量以十进制字符串传输。"""
    return _preview(_prepare(source, identity, logo))


def export_offer(
    source: Path,
    target: Path,
    *,
    offer_id: str,
    confirmed: bool,
    identity: dict | None = None,
    logo: Path | None = None,
) -> Path:
    """先复查已确认的报价版本，再写入独立的静态 XLSX 或 PDF。"""
    if confirmed is not True:
        raise ValueError("请核对客户抬头、所有产品及金额，并确认待核或排除的行不会对外列出。")
    snapshot = _prepare(source, identity, logo)
    if _preview(snapshot)["offer_id"] != offer_id:
        raise ValueError("工作簿、报价内容或抬头与预览不一致，请重新预览并确认。")
    verify_snapshot(snapshot)
    target = Path(target)
    ext = target.suffix.casefold()
    if ext == ".xlsx":
        from .workbook import export_excel

        return export_excel(snapshot.offer, target)
    if ext == ".pdf":
        from .pdf import pdf_bytes, save_pdf

        return save_pdf(pdf_bytes(snapshot.offer), target)
    raise ValueError("客户报价只支持另存为 XLSX 或 PDF。")
