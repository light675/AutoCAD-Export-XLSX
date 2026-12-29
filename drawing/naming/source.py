# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""为下料表、旧加工表、两行表头报价单和配套台账定位可补名行。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from drawing.columns import DIMS
from drawing.files import checksum as checksum
from drawing.part_table import IGNORE_TITLES, TOTALS, Header, cell_text, locate, row_data
from drawing.tabular import Sheet, read_sheets
from quote_data import number

from .types import MAX_TARGETS, Item


@dataclass
class Source:
    path: Path
    digest: str
    headers: dict[str, Header]
    rows: list[Item]
    skipped: list[str]
    reference: Path | None = None
    reference_digest: str = ""

    @property
    def missing(self):
        return [item for item in self.rows if item.missing]

    def check_current(self):
        if self.reference and checksum(self.reference) != self.reference_digest:
            raise ValueError("参考资料已变化，请重新分析后再使用这些建议。")
        if checksum(self.path) != self.digest:
            raise ValueError("原表在分析后发生了变化。请重新读取，以免把名称写入错误的行。")


class PreviewMismatch(ValueError):
    """当前下料表与预览时的版本不匹配。"""


def read_previewed_table(path: Path, document_id: str) -> Source:
    """只读核对预览身份。批准、路径检查及副本写入由调用方分别处理。"""
    source = inspect_table(path)
    if source.digest != document_id:
        raise PreviewMismatch("文件已变化，请重新查看缺名行。")
    return source


def _positive(value, *, dim=False, quantity=False):
    result = number(value, dim=dim, quantity=quantity)
    if result is None or result <= 0 or result > 1e8:
        return None
    return result


def as_item(record: dict, key: str, sheet: str, row: int, column: int) -> Item:
    return Item(
        key,
        sheet,
        row,
        column,
        str(record.get("部件编号") or "").strip(),
        str(record.get("部件名称") or "").strip(),
        tuple(_positive(record.get(k), dim=True) for k in DIMS),
        _positive(record.get("数量"), quantity=True),
        str(record.get("原始行") or "")[:3000],
        str(record.get("备注/工艺") or "")[:1500],
        str(record.get("图层") or record.get("文字图层") or "")[:512],
        str(record.get("图框ID") or "")[:120],
        str(record.get("材料") or "")[:100],
        frame_handle=str(record.get("图框Handle") or "").strip()[:80],
        layout=str(record.get("布局") or "").strip()[:120],
        title=str(record.get("所属图号/标题") or "").strip()[:160],
    )


def _is_data_line(row: Item, record):
    if sum(v is not None for v in row.sizes) >= 2:
        return True
    # 明细台账的尺寸可能是指向打印版的公式，保留可追溯的关联行。
    if record.get("对应报价行", "").isdigit():
        return True
    if record.get("规格") and re.search(r"\d+\s*[*xX×]\s*\d", record["规格"]):
        return True
    return bool(row.code and row.quantity and (row.notes or row.raw or row.layer))


def _entries(sheet: Sheet, i: int, header: Header, fields):
    for r in range(header.data - 1, len(sheet.rows)):
        if not sheet.rows[r] or (r, header.name_column - 1) in sheet.formulas:
            continue
        if any(TOTALS.match(v.strip()) for v in sheet.rows[r][:3]):
            continue
        record = row_data(sheet, r, fields)
        record["部件名称"] = cell_text(sheet, r, header.name_column - 1)
        item = as_item(record, f"S{i + 1}R{r + 1}", sheet.title, r + 1, header.name_column)
        if not _is_data_line(item, record):
            continue
        yield item, record.get("对应报价行", "")


def _combine(rows, links, headers):
    """将打印版与链接到该行的台账配成一个候选，两个表都缺名称时一起补。"""
    candidates = [name for name in headers if "报价" in name and "台账" not in name and "明细" not in name]
    if len(candidates) != 1:
        return rows
    table = candidates[0]
    by_row = {item.row: item for item in rows if item.sheet == table}
    changes = {}
    remove = set()
    for other, parent in links:
        if other.sheet == table or not parent.isdigit() or len(parent) > 7:
            continue
        main = by_row.get(int(parent))
        if not main or main.key in changes:
            continue
        if main.code and other.code and main.clean_code != other.clean_code:
            continue
        if main.dimensions and other.dimensions and main.dimensions != other.dimensions:
            continue
        if not main.missing and not other.missing:
            # 同一工作簿中的打印版和台账只提供一份证据，避免重复加权。
            if main.name != other.name:
                continue
            remove.add(other.key)
            target, peer = main, other
        else:
            target, peer = (main, other) if main.missing else (other, main)
        linked = ()
        if peer.missing:
            linked = ((peer.sheet, peer.row, peer.name_column),)
            remove.add(peer.key)
        changes[target.key] = replace(
            target,
            raw=target.raw or peer.raw,
            notes=" ".join([target.notes, peer.notes]).strip(),
            layer=target.layer or peer.layer,
            group=target.group or peer.group,
            frame_handle=target.frame_handle or peer.frame_handle,
            layout=target.layout or peer.layout,
            title=target.title or peer.title,
            code=target.code or peer.code,
            sizes=target.sizes if target.dimensions else peer.sizes,
            quantity=target.quantity or peer.quantity,
            linked=linked,
            paired_name="" if peer.missing else peer.name,
        )
    return [changes.get(x.key, x) for x in rows if x.key not in remove]


def inspect_table(path: Path) -> Source:
    path = Path(path)
    initial = checksum(path)
    sheets = read_sheets(path)
    protected = {}
    if path.suffix.casefold() == ".xlsx":
        from drawing.xlsx_xml import protections

        protected = protections(
            path, [s.title for s in sheets if not s.hidden and s.title not in IGNORE_TITLES]
        )
    headers = {}
    rows = []
    links = []
    skipped = []
    for i, sheet in enumerate(sheets):
        if sheet.hidden or sheet.title in IGNORE_TITLES:
            continue
        located = locate(sheet)
        if not located:
            continue
        head, fields = located
        blocked = set()
        if protected:
            guard = protected.get(sheet.title)
            if guard is None or guard.locked:
                skipped.append(f"「{sheet.title}」工作表受保护或缺少引用，未参与补名。")
                continue
            if head.append:
                right = max([sheet.width, *(area[2] for area in guard.areas)])
                if right >= 16384:
                    skipped.append(f"「{sheet.title}」没有追加名称列的空间。")
                    continue
                head = replace(head, name_column=right + 1)
            blocked = guard.blocked_rows(head.name_column, len(sheet.rows))
        ignored = 0
        headers[sheet.title] = head
        for item, parent in _entries(sheet, i, head, fields):
            if item.row in blocked:
                ignored += int(item.missing)
                continue
            rows.append(item)
            if parent:
                links.append((item, parent))
            if len(rows) > MAX_TARGETS:
                raise ValueError("单次最多分析 50000 行明细，请按工作表分批处理。")
        if ignored:
            skipped.append(f"「{sheet.title}」有 {ignored} 个空格位于合并单元格或公式范围内，已跳过。")
    if not headers:
        raise ValueError("未找到板件表头。请提供含尺寸、规格或长短边的 CSV / XLSX。")
    rows = _combine(rows, links, headers)
    if not rows:
        raise ValueError("表格中没有可定位的板件数据行。")
    result = Source(path, initial, headers, rows, skipped)
    result.check_current()
    return result
