# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""显式运行的实机检查。只生成和复测虚构样板间，不附着当前 AutoCAD 窗口。"""

import json
import tempfile
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from drawing.millwork import native
from drawing.millwork.assembly_reference import require_design
from drawing.millwork.cad import create_dxf
from drawing.millwork.fields import example
from drawing.millwork.inspection import inspect_pair
from drawing.millwork.plan import plan_house


def main():
    if not native.ready():
        raise SystemExit("未检测到 AutoCAD Core Console。")
    start = perf_counter()
    root = Path(__file__).resolve().parents[1] / ".phase1-cache" / ("autocad-" + uuid4().hex[:10])
    root.mkdir(parents=True)
    print("run", root.name, flush=True)
    tempfile.tempdir = str(root)
    plan = plan_house(example())
    dxf = create_dxf(plan, root / "fixture.dxf")
    dwg = native.create_dwg(dxf, root / "fixture.dwg")
    report = inspect_pair(dxf, dwg)
    require_design(plan, report.formulas)
    details = {
        "input": "fields.example",
        "seconds": round(perf_counter() - start, 2),
        "dxf_id": report.dxf_id,
        "dwg_id": report.dwg_id,
        "summary": report.summary(),
        "errors": report.errors[:10],
        "changes": [(d.code, d.fields) for d in report.differences[:10]],
        "views": report.views.page(limit=5) if report.views else None,
    }
    raw = json.dumps(details, ensure_ascii=False, indent=2)
    (root / "result.json").write_text(raw, "utf8")
    print(raw)
    if not report.matches or not report.views or not report.views.dim_count:
        raise SystemExit("实机复测未通过。")


if __name__ == "__main__":
    main()
