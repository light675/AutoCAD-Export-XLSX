# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""工作台预览与客户报价统一使用十进制定价。先逐项结算到分，再求和。"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, localcontext


def units_for(pieces, unit, size):
    with localcontext() as ctx:
        ctx.prec = 50
        qty = Decimal(str(pieces))
        if unit == "平方":
            qty *= Decimal(str(size[0])) * Decimal(str(size[1])) / 1_000_000
        elif unit == "米":
            qty *= Decimal(str(size[0])) / 1_000
        return qty


def line_amount(rate, quantity) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 50
        result = Decimal(str(rate)) * quantity
        if not result.is_finite() or abs(result) >= Decimal("1e15"):
            raise ValueError("行金额超出可核对的范围，请检查尺寸、数量和单价。")
        return result.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
