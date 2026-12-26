# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""扫描进度是独立的显式存档。只保存复核行和定位信息，不读取或保存工作台抬头和价格。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from drawing.files import publish_copy

from .review import EDITABLE, Review, check_evidence, validate_included
from .types import MAX_TOTAL_BOXES

MAX_BYTES = 128 * 1024 * 1024
TITLE = "复核进度"
FORMAT = "cad-export.scan-review.v1"
FIELDS = ("图框ID", "处理", "类别", *EDITABLE)


@dataclass
class Session:
    review: Review
    rows: list[dict]
    source: str
    page: int
    position: int = 0


def _images(review):
    result = {}
    for n in review.pages:
        path = review.image(n)
        with path.open("rb") as f:
            result[str(n)] = hashlib.file_digest(f, "sha256").hexdigest()
    return result


def _rows(rows, lines):
    if not isinstance(rows, list) or len(rows) > MAX_TOTAL_BOXES:
        raise ValueError("进度中的明细数量异常。")
    result = []
    for n, row in enumerate(rows, 1):
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("图框ID"), str)
            or row.get("图框ID") not in lines
        ):
            raise ValueError(f"进度中第 {n} 行找不到原图定位。")
        record = {}
        for key in FIELDS:
            if key not in row:
                continue
            value = row[key]
            if type(value) not in (str, float, int) or len(str(value)) > 32000:
                raise ValueError(f"进度中第 {n} 行的 {key} 无效。")
            record[key] = str(value)
        if record.get("处理") not in ("待核", "计入", "排除"):
            raise ValueError(f"进度中第 {n} 行的处理方式无效。")
        if record["处理"] == "计入":
            validate_included({k: record.get(k, "") for k in EDITABLE}, n)
        result.append(record)
    return result


def _source(raw):
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > 256
        or any(t in raw for t in ("\n", "\r", "/", "\\", ":", "\0"))
    ):
        return "扫描件"
    return raw


def save_session(session: Session) -> Path:
    review = session.review
    if session.page not in review.pages:
        raise ValueError("当前页码无效。")
    if len(review.lines) > MAX_TOTAL_BOXES:
        raise ValueError("定位行过多，请分批复核。")
    base = review.directory / "review.json"
    with base.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != review.digest:
            raise ValueError("原始识别记录已改变，无法保存关联进度。")
    extra = [r for key, r in review.lines.items() if key not in review.base_keys]
    check_evidence(extra, review.pages)
    data = {
        "format": FORMAT,
        "review_sha256": review.digest,
        "pages_sha256": _images(review),
        "source": _source(session.source),
        "page": session.page,
        "row": max(0, session.position),
        "extra": extra,
        "rows": _rows(session.rows, review.lines),
    }
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    if len(payload) > MAX_BYTES:
        raise ValueError("进度文件太大，请分批复核。")
    name = f"{TITLE}_{datetime.now():%Y%m%d_%H%M%S}.json"
    return publish_copy(review.directory / name, lambda p: p.write_bytes(payload))


def load_session(path: Path) -> Session:
    """不接受 JSON 中的路径。必须把 review.json 和原始预览图保留在同一目录。"""
    path = Path(path).resolve()
    if path.suffix.lower() != ".json" or path.parent.name != "扫描复核":
        raise ValueError("请选择导出目录内「扫描复核」文件夹中的识别记录或已保存进度。")
    review = Review.open(path.parent.parent)
    if path.name.lower() == "review.json":
        source = review.source or path.parent.parent.name
        return Session(
            review, [{**r, "处理": "待核"} for r in review.items], _source(source), min(review.pages)
        )
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("进度文件过大。")
    try:
        obj = json.loads(path.read_bytes())
        if obj["format"] != FORMAT:
            raise ValueError("无法识别此进度文件的版本。")
        if obj["review_sha256"] != review.digest or obj["pages_sha256"] != _images(review):
            raise ValueError("原文记录或预览图与进度文件不一致，请使用同一批次的文件。")
        page, position = obj["page"], obj["row"]
        if type(page) is not int or page not in review.pages or type(position) is not int or position < 0:
            raise ValueError("保存的位置异常。")
        extra = check_evidence(obj["extra"], review.pages)
        if review.lines.keys() & extra.keys() or len(extra) + len(review.lines) > MAX_TOTAL_BOXES:
            raise ValueError("进度中存在重复定位号或额外记录过多。")
        review.lines.update(extra)
        return Session(review, _rows(obj["rows"], review.lines), _source(obj["source"]), page, position)
    except (TypeError, KeyError, AttributeError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("复核进度内容损坏或格式不正确。") from exc
