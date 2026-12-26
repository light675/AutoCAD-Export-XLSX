# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""先核对同一条记录，再利用原文、已确认的同规格数据与本地近邻。歧义行保留人工选择。"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from cutlist_parser import parse_block_cutlist

from .neighbors import Neighbors
from .source import Source, as_item, inspect_table
from .terms import ALIASES, terms
from .types import Item, Suggestion, checked_name


@dataclass
class Plan:
    source: Source
    suggestions: dict[str, Suggestion] = field(default_factory=dict)
    alternatives: dict[str, list[str]] = field(default_factory=dict)
    reference_count: int = 0

    def sorted_items(self):
        return sorted(
            self.source.missing,
            key=lambda x: (
                -self.suggestions[x.key].confidence if x.key in self.suggestions else 1,
                x.sheet,
                x.row,
            ),
        )


def context_text(row: Item) -> str:
    return " ｜ ".join(x for x in (row.raw, row.notes, row.layer) if x).strip()


def _safe(name):
    try:
        result = checked_name(name)
    except ValueError:
        return ""
    # 避免将疑似联系方式、路径、长公式或只有编号的文本传播为名称。
    if re.search(r"\d{7}|https?://|[@\\]|(?:\d+\s*[x×*]\s*){2}", result, re.IGNORECASE):
        return ""
    if re.fullmatch(r"[A-Za-z]*[-_]?\d+[A-Za-z_-]*|备料|加工说明|板件|待定|未确认|其他", result):
        return ""
    return result


def _single(names):
    return next(iter(names)) if len(names) == 1 else ""


def _from_formula(item: Item) -> str:
    if not item.raw or not item.dimensions or not re.search(r"\d\s*[*×xX]\s*\d", item.raw):
        return ""
    records, _ = parse_block_cutlist(item.raw)
    names = set()
    for row in records:
        dims = tuple(sorted((float(row["L"]), float(row["W"])), reverse=True))
        if any(abs(a - b) > 0.01 for a, b in zip(dims, item.dimensions[:2])):
            continue
        if item.sizes[2] and abs(float(row["T"]) - item.sizes[2]) > 0.01:
            continue
        labels = terms(row["name"])
        if len(labels) == 1:
            names.add(labels[0])
    return _single(names)


def _compatible(n1, n2):
    if n1 == n2:
        return True
    a, b = terms(n1), terms(n2)
    if len(a) != 1 or len(b) != 1:
        return False
    return a[0].endswith(b[0]) or b[0].endswith(a[0])


class Catalog:
    def __init__(self, known: list[Item]):
        self.by_exact = defaultdict(Counter)
        self.by_size = defaultdict(Counter)
        self.by_shape = defaultdict(Counter)
        self.by_code = defaultdict(Counter)
        samples = []
        for row in known:
            name = _safe(row.name)
            if not name:
                continue
            code, dims = row.clean_code, row.dimensions
            if code:
                self.by_code[code][name] += 1
            if dims:
                if code:
                    self.by_exact[code, dims][name] += 1
                self.by_size[dims][name] += 1
                self.by_shape[dims[:2]][name] += 1
                samples.append(row)
        self.model = Neighbors(samples)
        self._nearest = {}

    def predict(self, item: Item) -> tuple[Suggestion | None, list[str]]:
        code, dims = item.clean_code, item.dimensions

        def result(name, score, method, reason):
            return Suggestion(item.key, name, score, method, reason), []

        if paired := _safe(item.paired_name):
            return result(paired, 0.99, "关联台账", "同一工作簿中，报价行与另一张表的对应行有明确关联。")
        explicit = _from_formula(item)
        strong = self.by_exact.get((code, dims), {})
        exact = _single(strong)
        raw_terms = list(dict.fromkeys(terms(item.raw) + terms(item.notes)))
        if explicit:
            if exact and not _compatible(explicit, exact):
                return None, [explicit, exact]
            return result(explicit, 0.98, "原文标注", "原始标注中的名称与本行尺寸对应。")
        if exact and dims and all(dims):
            if raw_terms and not any(_compatible(exact, x) for x in raw_terms):
                return None, list(dict.fromkeys([exact, *raw_terms]))
            return result(exact, 0.96, "同号同规格", "参考记录中编号和三项规格均匹配，已知名称唯一。")
        if len(raw_terms) > 1:
            return None, raw_terms
        if len(raw_terms) == 1:
            title = raw_terms[0]
            if title == "整柜" and (not dims or not dims[2] or dims[2] < 100):
                return None, [title]
            if re.search(r"\d\s*[x×*]\s*\d+.*?=\s*\d+\s*" + re.escape(title), item.raw, re.IGNORECASE):
                return None, [title]
            direct = any(ALIASES.get(x.strip().casefold()) == title for x in (item.raw, item.notes))
            if direct:
                return result(title, 0.92, "部件标注", "备注或原始行仅包含明确的部件名。")
            return result(title, 0.72, "备注线索", "备注中出现该部件词，也可能是相邻位置或工艺说明。")
        if exact:
            return result(exact, 0.83, "同号两边", "参考记录编号及两边相同，缺少厚度证据。")
        if len(strong) > 1:
            return None, list(strong)[:8]
        layer = terms(item.layer)
        if len(layer) == 1:
            return result(layer[0], 0.79, "图层名称", "由所在图层的部件词推测，需确认图层是否为专用图层。")
        if name := _single(self.by_code.get(code, {})):
            return result(name, 0.76, "同编号", "参考记录中该编号仅有一个名称，尺寸不完全相同。")
        if dims:
            matches = self.by_size.get(dims, {}) if dims[2] else self.by_shape.get(dims[:2], {})
            if len(matches) == 1:
                name = next(iter(matches))
                score = 0.77 if dims[2] else 0.65
                return result(
                    name, score, "同尺寸", "参考表中相同尺寸只出现一个名称，不同安装位置仍可能有不同用途。"
                )
            if len(matches) > 1:
                return None, list(matches)[:8]
            if dims not in self._nearest:
                self._nearest[dims] = self.model.predict(item)
            if guess := self._nearest[dims]:
                return result(guess.name, guess.confidence, guess.method, guess.reason)
        return None, []


def suggest(rows: list[Item], reference: list[Item] | None = None):
    catalog = Catalog([r for r in [*rows, *(reference or ())] if not r.missing])
    predictions = {}
    ambiguous = {}
    for row in rows:
        if not row.missing:
            continue
        recommendation, conflicts = catalog.predict(row)
        if recommendation:
            predictions[row.key] = recommendation
        elif conflicts:
            ambiguous[row.key] = conflicts
    return predictions, ambiguous


def reference_rows(path: Path) -> list[Item]:
    if path.suffix.casefold() == ".dxf":
        from export_factory_csv import analyze_dxf

        tables = analyze_dxf(path)
        return [as_item(row, f"R{i}", "DXF", i, 0) for i, row in enumerate(tables.latest, 1)]
    return inspect_table(path).rows


def plan_names(path: Path, reference: Path | None = None) -> Plan:
    source = inspect_table(Path(path))
    additional = []
    if reference:
        ref = Path(reference)
        if ref.samefile(source.path):
            raise ValueError("原表已自动参与匹配，无需再次指定为参考文件。")
        additional = [r for r in reference_rows(ref) if not r.missing]
    predictions, ambiguous = suggest(source.rows, additional)
    return Plan(source, predictions, ambiguous, len(additional))
