# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从完整出图记录取数。试排期间复核源文件版本，试算另建目录。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .archive import reopen_delivery
from .assembly_reference import require_design
from .inspection import read_formulas
from .quotation import _review, verified
from .stock import StockOptions, Trial, simulate
from .stock_books import write_book
from .stock_pdf import preview_layout
from .workflow import DRAWING_DXF, Job, _stamp, stage

PDF = "原板试排图.pdf"
BOOK = "材料试算与位置.xlsx"


@dataclass(frozen=True)
class StockPreview:
    source: Job
    version: str
    layout: Trial
    pdf: bytes

    def verify(self):
        folder = self.source.folder
        if _stamp(folder / "出图记录.json") != self.version:
            raise ValueError("成品已发生变化，请重新打开成品试算。")
        plan, job = reopen_delivery(folder)
        if (
            job != self.source
            or plan.project != self.layout.plan.project
            or plan.pieces != self.layout.plan.pieces
        ):
            raise ValueError("成品或试排参数已发生变化，请重新打开成品试算。")

    def save(self, output: Path):
        self.verify()
        with stage(output, "原板试排") as (folder, dest):
            write_book(self.layout, folder / BOOK)
            (folder / PDF).write_bytes(self.pdf)
            self.verify()
        return dest


def preview_stock(folder: Path, options: StockOptions, *, brief_id="", feedback=None, measurement=None):
    """需要本软件已确认的整套图。锁定成品原件、试排参数及可选的 AI 复核记录。"""
    folder = Path(folder)
    version = _stamp(folder / "出图记录.json")
    plan, job = reopen_delivery(folder)
    if brief_id and job.brief_id != brief_id:
        raise ValueError("成品与需求书版本不同，请重新打开成品。")
    notes, audit = _review(job, feedback, measurement)
    if not verified(plan, job, audit):
        raise ValueError("成品存在图面、实测差异或缺少完整核验，暂不试排。请先复测图纸。")
    require_design(plan, read_formulas(folder / DRAWING_DXF))
    trial = simulate(plan, options, notes=notes if feedback is not None else None)
    result = StockPreview(job, version, trial, preview_layout(trial))
    result.verify()
    return result
