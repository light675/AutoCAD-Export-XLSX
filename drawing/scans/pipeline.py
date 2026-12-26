# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扫描件到报价候选与证据清单的适配层。每页独立，不跨页沿用表头或名称。"""

from __future__ import annotations

import json
from pathlib import Path

from .context import link_titles
from .group_codes import link_group_codes
from .pages import frames
from .rows import readings, without_fragments
from .types import MAX_TOTAL_BOXES, Progress, ScanPage, ScanSettings


def _record(bounds):
    return dict(zip(("左", "上", "右", "下"), bounds))


def append_page(tables, page: ScanPage, threshold: float = 0.85) -> None:
    from export_factory_csv import add_issue

    found = low = 0
    words = page.words if page.native else without_fragments(page.words)
    entries = readings(words)
    if page.dividers is not None:
        link_titles(entries, page.dividers)
        link_group_codes(entries, page.dividers)
    for n, entry in enumerate(entries, 1):
        anchor = f"P{page.number:03d}-{n:04d}"
        score = entry.confidence
        low_score = not page.native and score < threshold
        low += int(low_score)
        warning = "，".join(filter(None, ["低置信度" if low_score else "", entry.warning]))
        links = [f"P{page.number:03d}-{i:04d}" for i in entry.context]
        if links:
            source = "同组编号与小计" if entry.inferred == "合并编号" else "上方标注"
            hint = f"{entry.inferred}参考{source}，需核对 " + "、".join(links)
            warning = "，".join(filter(None, [warning, hint]))
        evidence = {"定位号": anchor, "页码": page.number}
        tables.ocr_lines.append(
            {
                **evidence,
                "类型": entry.kind,
                "识别原文": entry.raw,
                "置信度": None if page.native else score,
                "核查提示": warning,
                "关联标注": "、".join(links),
                **_record(entry.bounds),
            }
        )
        for word in entry.words:
            tables.ocr_cells.append(
                {
                    **evidence,
                    "文字": word.text,
                    "置信度": None if page.native else word.score,
                    **_record(word.box),
                }
            )
        x1, y1, x2, y2 = entry.bounds
        center = ((x1 + x2) / 2, (y1 + y2) / 2)
        if warning:
            add_issue(
                tables.issues,
                "中-扫描核对",
                warning,
                f"请在「扫描原文」核对 {anchor}。"
                + ("来自 PDF 文字层。" if page.native else f"本行最低分 {score:.1%}。"),
                layout=page.label,
                obj=anchor,
                point=center,
                raw=entry.raw,
            )
        if entry.pair:
            tables.pairs.append(
                {
                    **entry.pair,
                    "原始标注": entry.raw,
                    "图框ID": anchor,
                    "布局": page.label,
                    "图层": "扫描件",
                    "文字Handle": anchor,
                    "X": center[0],
                    "Y": center[1],
                }
            )
        for row in entry.rows:
            found += 1
            flags = "，".join(filter(None, [warning, row.get("疑似待复核/提示", "")]))
            tables.latest.append(
                {
                    **row,
                    "原始行": entry.raw,
                    "布局": page.label,
                    "图框ID": anchor,
                    "文字图层": "扫描件",
                    "文字Handle": anchor,
                    "识别来源": f"PDF 文字层 · {anchor}" if page.native else f"OCR {score:.1%} · {anchor}",
                    "图框中心X": center[0],
                    "图框中心Y": center[1],
                    "疑似待复核/提示": flags,
                    "版本状态": "扫描待核",
                }
            )
    if not page.words:
        page.warnings.append("未检测到文字，请检查清晰度、对比度和方向")
    elif not found:
        page.warnings.append("有文字，未还原出完整的下料行，请查阅扫描原文")
    for detail in page.warnings:
        add_issue(tables.issues, "中-扫描核对", "请核对扫描页", detail, layout=page.label, obj=page.label)
    tables.ocr_pages.append(
        {
            "页码": page.number,
            "读取方式": "PDF 文字层" if page.native else "离线 OCR",
            "明细": found,
            "文字框": len(words),
            "低分行": low,
            "旋转": page.rotation,
            "纠偏": page.deskew,
            "像素宽": page.width,
            "像素高": page.height,
            "预览图": page.preview,
            "说明": "，".join(page.warnings) or "请对照原图复核",
        }
    )


def read_page(pil, page_num, settings, engine, preview_dir=None, progress=lambda _: None, *, straighten=True):
    import cv2
    from PIL import Image

    from .imaging import clear_rules, horizontal_dividers, normalize, rotate

    clockwise = 0 if settings.rotation == "auto" else int(settings.rotation)
    original, angle = normalize(pil, clockwise, straighten=straighten)
    image = clear_rules(original)
    boxes = engine.detect(image, settings.tile, progress)
    if settings.rotation == "auto":
        clockwise = engine.orientation(image, boxes)
        if clockwise:
            h, w = original.shape[:2]
            original = rotate(original, clockwise)
            image = rotate(image, clockwise)
            if clockwise in (90, 270):
                # 侧放检测会漏掉窄的单字数字，在正向页面重做检测。
                progress("已校正页面方向，复查数字和短标注")
                boxes = engine.detect(image, settings.tile, progress)
            else:
                boxes = [b.rotate(clockwise, w, h) for b in boxes]
    words = engine.recognize(image, boxes, progress)
    h, w = image.shape[:2]
    page = ScanPage(page_num, w, h, words, clockwise, angle)
    page.dividers = horizontal_dividers(cv2.cvtColor(original, cv2.COLOR_BGR2GRAY))
    if any(b.clipped for b in boxes):
        page.warnings.append("部分标注靠近分块边缘，请核查是否截断")
    if preview_dir is not None:
        _preview(page, Image.fromarray(cv2.cvtColor(original, cv2.COLOR_BGR2RGB)), preview_dir)
    return page


def _preview(page, image, folder):
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    page.preview = f"page-{page.number:04d}.jpg"
    image.thumbnail((3200, 3200), Image.Resampling.LANCZOS)
    image.save(folder / page.preview, quality=93, subsampling=0)


def _dividers(image):
    try:
        import numpy as np

        from .imaging import horizontal_dividers
    except ImportError:
        # 仅安装 PDF 依赖时可以直接读取文字，跳过跨行补全。
        return None
    return horizontal_dividers(np.asarray(image.convert("L")))


def _engine():
    try:
        from .inference import OfflineOCR
    except ImportError as exc:
        raise ValueError("未能加载本地识别组件，请完整解压或安装 requirements-scan.txt。") from exc
    return OfflineOCR()


def analyze_scan(
    path: Path,
    settings: ScanSettings | None = None,
    *,
    stage: Path | None = None,
    progress: Progress = lambda _: None,
    engine=None,
):
    from export_factory_csv import ExportTables, add_issue

    settings = settings or ScanSettings()
    settings.validate()
    tables = ExportTables()
    preview_dir = stage / "扫描复核" if stage else None
    for n, total, image, native in frames(path, settings):

        def message(detail, current=n, pages=total):
            progress(f"扫描 {current}/{pages} 页 · {detail}")

        if native:
            message("直接读取 PDF 文字与位置")
            page = ScanPage(n, image.width, image.height, native, native=True, dividers=_dividers(image))
            if preview_dir is not None:
                _preview(page, image, preview_dir)
        else:
            if engine is None:
                message("加载本地 OCR 模型")
                engine = _engine()
            message("定位文字")
            page = read_page(image, n, settings, engine, preview_dir, message)
        if len(tables.ocr_cells) + len(page.words) > MAX_TOTAL_BOXES:
            raise ValueError("本次扫描文字过多，请在导出设置里缩小页码范围，分批导出。")
        append_page(tables, page, settings.threshold)
    if tables.latest:
        add_issue(
            tables.issues,
            "中-扫描复核",
            "扫描件需逐行确认",
            f"扫描得到 {len(tables.latest)} 行候选，默认均不计入金额。请对照扫描件后再决定是否计入。",
        )
    if stage:
        save_review(tables, stage, path.name)
    return tables


def save_review(tables, stage, source=""):
    preview_dir = stage / "扫描复核"
    preview_dir.mkdir(exist_ok=True, parents=True)
    headers = {line["定位号"]: [] for line in tables.ocr_lines if line["类型"] == "表头"}
    for cell in tables.ocr_cells:
        if cell["定位号"] in headers:
            headers[cell["定位号"]].append(cell)
    meta = {
        "version": 1,
        "headers": headers,
        # 紧凑保存原始分框，方便复核时框选多行，不必再次执行 OCR。
        "words": [
            [w[k] for k in ("定位号", "文字", "置信度", "左", "上", "右", "下")] for w in tables.ocr_cells
        ],
        "source": source,
        "pages": tables.ocr_pages,
        "lines": tables.ocr_lines,
        "items": tables.latest,
    }
    (preview_dir / "review.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
