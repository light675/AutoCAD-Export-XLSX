# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""页眉信息和可公开给客户的报价行。仅以下字段允许传入文档渲染层。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path


def trimmed(value, places=6):
    if value is None:
        return ""
    d = Decimal(str(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return format(d, "f").rstrip("0").rstrip(".") if places else format(d, "f")


@dataclass(frozen=True)
class Identity:
    company: str = ""
    contact: str = ""
    customer: str = ""
    project: str = ""
    serial: str = ""
    issued: str = ""
    note: str = ""
    logo: bytes = field(default=b"", repr=False)

    def __post_init__(self):
        if not self.issued:
            object.__setattr__(self, "issued", date.today().isoformat())
        for key, limit in (
            ("company", 120),
            ("contact", 100),
            ("customer", 100),
            ("project", 120),
            ("serial", 40),
            ("issued", 24),
            ("note", 300),
        ):
            v = getattr(self, key)
            if not isinstance(v, str) or len(v) > limit or any(ord(c) < 32 and c != "\n" for c in v):
                raise ValueError("请缩短报价抬头或说明，并移除控制字符。")


@dataclass(frozen=True)
class Item:
    code: str
    name: str
    size: str
    pieces: int | None
    unit: str
    quantity: Decimal
    price: Decimal
    amount: Decimal
    fee: bool = False

    @property
    def price_text(self):
        return (
            f"{self.price:,.2f}" if self.price == self.price.quantize(Decimal(".01")) else trimmed(self.price)
        )

    def display(self, number):
        return (
            str(number),
            self.code or "—",
            self.name,
            self.size or "—",
            str(self.pieces) if self.pieces else "—",
            trimmed(self.quantity),
            self.unit,
            self.price_text,
            f"{self.amount:,.2f}",
        )


@dataclass(frozen=True)
class Offer:
    identity: Identity
    items: tuple[Item, ...]

    def __post_init__(self):
        if not self.items or not any(not i.fee for i in self.items):
            raise ValueError("客户报价至少要有一个产品。")

    @property
    def total(self):
        return sum((x.amount for x in self.items), Decimal("0.00"))

    @property
    def products(self):
        return sum(not i.fee for i in self.items)

    @property
    def fees(self):
        return len(self.items) - self.products


@dataclass(frozen=True)
class Snapshot:
    """来源指纹和未计入的数量仅用于界面确认，绝不传给输出文件。"""

    path: Path
    digest: str
    offer: Offer
    pending: int
    excluded: int
