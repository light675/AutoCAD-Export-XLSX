# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只装载本次试画的局部数据。查看校样和三维图不会签署确认。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from drawing.cabinet.model import Panel

from .assembly_reference import require_design
from .inspection import TOLERANCE, read_formulas
from .paired_solids import panel
from .plan import Piece, Plan, Position
from .solids import _at_positions
from .workflow import SAMPLE_DXF, SAMPLE_PDF, sample_record, verify_sample_files

CHECKS = "03_交叉核验.xlsx"


@dataclass(frozen=True)
class SampleBoard:
    piece: Piece
    panel: Panel
    position: Position


@dataclass(frozen=True)
class SampleView:
    scope: Plan
    boards: tuple[SampleBoard, ...]
    pdf: bytes
    report_id: str

    @property
    def unit(self):
        return self.scope.units[0]

    @property
    def measured(self):
        return self.unit.section == "cabinets"


def _boards(scope, report):
    pieces = {p.code: p for p in scope.pieces}
    (unit,) = scope.units
    if unit.section == "cabinets":
        measured = report.measurements.model.groups()
        for code, planned in sorted(report.formulas.model.groups().items()):
            for expected, actual in _at_positions(planned, measured[code], TOLERANCE):
                position = unit.positions[int(expected.handle) - 1]
                yield SampleBoard(pieces[code], panel(actual), position)
        return
    # 护墙板和门套在交付图使用平面详图。这里根据局部需求的安装位置演示装配关系。
    for i, p in enumerate(unit.positions, 1):
        item = pieces[p.code]
        b = p.box
        shape = Panel.from_min(
            str(i),
            item.measure.name,
            (b.x - unit.box.x, p.offset, b.z - unit.box.z),
            (b.w, p.depth, b.h),
            group=unit.key,
            role="other",
        )
        yield SampleBoard(item, shape, p)


def load_sample(plan: Plan, folder: Path) -> SampleView:
    payload = sample_record(plan, folder)
    verify_sample_files(plan, folder, payload)
    scope = plan.sample(payload["owner"])
    path = folder / SAMPLE_PDF
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("试画校样文件过大。")
    pdf = path.read_bytes()
    reading = read_formulas(folder / SAMPLE_DXF)
    report = require_design(scope, reading)
    boards = tuple(_boards(scope, report))
    if not boards or len(boards) != scope.count:
        raise ValueError("三维板件数量与试画范围不符，请重新试画。")
    if payload != sample_record(plan, folder):
        raise ValueError("试画记录发生变化，请重新打开。")
    verify_sample_files(plan, folder, payload)
    return SampleView(scope, boards, pdf, payload["files"].get(CHECKS, ""))
