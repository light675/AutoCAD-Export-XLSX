# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""把需求拆出的板位与 CAD 的柜体逐件对照，避免两种格式共同带错。

X 和 Y 是图纸展开区的位置，按每个柜的中心坐标推算统一平移。
Z 保留柜内的安装标高。不会对每块板分别归零，也不旋转或缩放结果。
"""

from __future__ import annotations

from collections import defaultdict
from statistics import median

from .inspection import Audit, Reading, compare
from .plan import Plan
from .solids import Model, Solid


def _origin(positions, actual, axis):
    if not actual:
        return 0.0
    source = [p.box.center[0] if axis == 0 else p.offset + p.depth / 2 for p in positions]
    return median(s.center[axis] for s in actual) - median(source)


def design_check(plan: Plan, actual: Reading) -> Audit:
    """需求的件数、开向和位置由参数拆板得到，实际坐标和尺寸来自 ACIS 顶点。"""
    expected = plan.expected()
    model = expected.model = Model()
    by_cabinet = defaultdict(list)
    if actual.model:
        for part in actual.model.solids:
            by_cabinet[part.cabinet].append(part)
    for unit in plan.units:
        if unit.section != "cabinets":
            continue
        members = by_cabinet[unit.key]
        dx, dy = (_origin(unit.positions, members, k) for k in (0, 1))
        for i, p in enumerate(unit.positions, 1):
            x, z = p.box.center
            center = (x + dx, p.offset + p.depth / 2 + dy, z - unit.box.z)
            model.owners[p.code] = unit.key
            model.solids.append(
                Solid(str(i), unit.key, p.code, p.kind, p.hinge or "-", center, (p.box.w, p.depth, p.box.h))
            )
    result = compare(expected, actual)
    if model.solids and actual.model is None:
        expected.errors.append("未能读取柜体三维装配。")
    if actual.model and model.owners != actual.model.owners:
        expected.errors.append("下料公式与需求中的柜体归属不一致。")
    return result


def require_design(plan: Plan, actual: Reading) -> Audit:
    report = design_check(plan, actual)
    if not report.matches:
        problems = report.errors[:3] or [f"{d.code} {'、'.join(d.fields)}" for d in report.differences[:3]]
        raise ValueError("试画或成品与当前需求不符。" + "。".join(problems or ["请核对板号、位置和尺寸。"]))
    return report
