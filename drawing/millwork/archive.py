# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""从已完成的出图目录恢复桌面预览。重新提交 AI 复核时仍会重新测量图纸。"""

from __future__ import annotations

from pathlib import Path

from .form import load_form
from .plan import plan_house
from .workflow import BRIEF, DRAWING_DWG, DRAWING_DXF, Job, _plain, _stamp


def reopen_delivery(folder: Path):
    from drawing.contracts.codec import decode

    folder = Path(folder)
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        raise ValueError("请选择生成时的全屋出图目录。")
    record = _plain(folder / "出图记录.json")
    if record.stat().st_size > 196608:
        raise ValueError("出图记录过大，请检查文件。")
    data = decode(record.read_bytes())
    required = (BRIEF, DRAWING_DXF, DRAWING_DWG, "全屋校对图.pdf", "03_交叉核验.xlsx")
    signatures = data.get("files")
    if not isinstance(signatures, dict) or not set(required) <= signatures.keys():
        raise ValueError("出图记录不完整，请从原始成品目录继续。")
    # 只按软件预设的文件名核对本次要打开的内容，记录中的其他路径不跟随。
    for name in required:
        path = folder / name
        if _stamp(path) != signatures[name] or path.stat().st_nlink != 1:
            raise ValueError(f"{name} 已发生变化。请在更多菜单中选择复核已有 DXF 与 DWG。")
    if data.get("dxf_id") != signatures[DRAWING_DXF] or data.get("dwg_id") != signatures[DRAWING_DWG]:
        raise ValueError("成品记录与图纸指纹不一致。")
    plan = plan_house(load_form(folder / BRIEF))
    plan.brief.require()
    if data.get("brief_id") != plan.brief.digest:
        raise ValueError("需求书与成品图不属于同一版本。")
    summary = data.get("summary")
    if not isinstance(summary, dict) or any(
        type(summary.get(key)) is not int or not 0 <= summary[key] <= 20000
        for key in ("一致", "差异", "无法核验", "DXF件数", "DWG件数")
    ):
        raise ValueError("出图记录缺少原始核验结果。")
    return plan, Job(
        folder,
        "已恢复成品，以下为出图时结果",
        required,
        "",
        plan.brief.digest,
        plan.count,
        summary,
        signatures["03_交叉核验.xlsx"],
    )


def remeasure_delivery(job: Job, output: Path, *, review=None):
    from .workflow import measure_and_save

    folder = job.folder
    _, current = reopen_delivery(folder)
    if current.brief_id != job.brief_id:
        raise ValueError("出图目录与当前需求不符，请重新打开对应成品。")
    return measure_and_save(
        folder / DRAWING_DXF, folder / DRAWING_DWG, output, review=review, include_project=True
    )
