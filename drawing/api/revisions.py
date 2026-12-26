# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""回应两份明细的差异与匹配证据，保护本机文件名和客户资料。"""

from __future__ import annotations

from drawing.revisions.catalog import Entry
from drawing.revisions.match import compare_documents
from drawing.revisions.report import export_comparison

from .schema import check, flag, output_file, project_from, save_file

LIMIT = 2000


def _source(root, key, data):
    folder = root / key
    folder.mkdir()
    path = save_file(folder, data[key])
    return path, project_from(data.get(key + "_project", {}), folder)


def _entry(part, verbose):
    if part is None:
        return None
    if isinstance(part, Entry):
        return part.payload(evidence=verbose)
    value = {
        "quote_row": part.line,
        "location": part.location_text(),
        "code": part.code,
        "name": part.name,
        "mm": list(part.mm),
        "qty": part.pieces,
        "unit": part.unit,
        "price": part.price,
        "action": part.action,
        "material": part.material,
        "process": part.process,
    }
    if verbose:
        value.update(
            handle=part.handle,
            layout=part.layout,
            raw=part.raw,
            reason=part.reason,
            quantity_source=part.quantity_source,
        )
    return value


def compare(data, root):
    check(
        data,
        {
            "before",
            "after",
            "before_project",
            "after_project",
            "include_excel",
            "include_evidence",
            "include_same",
            "actions_only",
            "catalog_only",
        },
        {"before", "after"},
    )
    excel = flag(data, "include_excel")
    verbose = flag(data, "include_evidence")
    all_rows = flag(data, "include_same")
    actions = flag(data, "actions_only")
    catalog = flag(data, "catalog_only")
    if actions and all_rows:
        raise ValueError("只看处理变化和包含一致行不能同时启用。")
    a, old = _source(root, "before", data)
    b, new = _source(root, "after", data)
    diff = compare_documents(a, b, old, after_project=new, catalog_only=catalog)
    rows = diff.numbered(include_same=all_rows, actions_only=actions)
    result = {
        **diff.scope,
        "before_rows": diff.before.count,
        "after_rows": diff.after.count,
        "counts": dict(diff.counts),
        "action_summary": diff.action_summary,
        "warnings": diff.warnings,
        "rows": [
            {
                "number": n,
                "status": row.status,
                "fields": list(row.fields),
                "reason": row.reason,
                "before": _entry(row.old, verbose),
                "after": _entry(row.new, verbose),
            }
            for n, row in rows[:LIMIT]
        ],
        "truncated": len(rows) > LIMIT,
    }
    if excel:
        result["file"] = output_file(export_comparison(diff, root / "版本对照.xlsx"))
    return result
