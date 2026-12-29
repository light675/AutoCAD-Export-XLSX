# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""只写副本。每个非修改区间按原始字节比较，再重新加载校订结果。"""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path

from .books import audit_book
from .index import file_hash
from .patches import compile_plan
from .plan import LABEL, Plan, signature

CHUNK = 4 * 1024 * 1024


def _transfer(src, dest, limit=None, compare=False):
    while limit is None or limit > 0:
        size = CHUNK if limit is None else min(limit, CHUNK)
        data = src.read(size)
        if not data:
            if limit or (compare and dest.read(1)):
                raise ValueError("源文件被截断或副本尾部不完整。")
            return
        if compare:
            if dest.read(len(data)) != data:
                raise ValueError("副本的非修改区间与原件不一致。")
        else:
            dest.write(data)
        if limit is not None:
            limit -= len(data)


def copy_checked(source: Path, target: Path, changes):
    """两个独立阶段。按原始偏移校验旧值、写入，再从磁盘回读逐段比较。"""
    for compare in (False, True):
        with source.open("rb") as before, target.open("rb" if compare else "xb") as after:
            for p in changes:
                _transfer(before, after, p.start - before.tell(), compare)
                if before.read(len(p.old)) != p.old:
                    raise ValueError("原始值与建议不一致。")
                if compare:
                    if after.read(len(p.new)) != p.new:
                        raise ValueError("回读改动未通过。")
                else:
                    after.write(p.new)
            _transfer(before, after, compare=compare)


def verify(plan, compiled, path):
    import ezdxf

    index = plan.source
    doc = ezdxf.readfile(path)
    if doc.dxfversion != index.version or doc.units != index.units:
        raise ValueError("保存后图纸版本或单位发生变化，已取消发布。")
    if compiled.labels:
        layer = doc.layers.get(compiled.label_layer)
        if layer.dxf.plot != 0 or layer.dxf.flags != 0:
            raise ValueError("新标签图层的打印状态异常。")
    for edit in plan.edits:
        if edit.key not in compiled.chosen:
            continue
        before = edit.target
        ent = doc.entitydb.get(before.handle)
        if (
            ent is None
            or ent.dxftype() != before.kind
            or ent.dxf.owner.upper() != before.owner
            or ent.dxf.layer != before.layer
        ):
            raise ValueError(f"对象 {before.handle} 回读后类型或归属有变化。")
        if before.kind == "ATTRIB":
            parent = doc.entitydb.get(before.owner)
            if (
                not parent
                or parent.dxftype() != "INSERT"
                or ent not in parent.attribs
                or ent.dxf.tag != before.field_name
            ):
                raise ValueError(f"属性 {before.handle} 的实际归属块未通过复核。")
        if edit.kind == LABEL:
            new = doc.entitydb.get(compiled.labels[edit.key])
            if not new or new.dxftype() != "TEXT" or new.dxf.text != compiled.chosen[edit.key]:
                raise ValueError("新增标签未正确写入图纸。")
            if (
                new.dxf.layer != compiled.label_layer
                or new.dxf.owner != before.owner
                or new.dxf.halign != 1
                or new.dxf.valign != 2
                or new.dxf.rotation != edit.orientation
                or not math.isclose(new.dxf.height, compiled.label_heights[edit.key], abs_tol=1e-8)
                or math.dist(new.dxf.align_point, before.coord) > 1e-5
            ):
                raise ValueError("新增文字的图层、对齐或定位异常。")
        else:
            value = ent.text if before.kind == "MTEXT" else ent.dxf.text
            if value != compiled.expected[before.handle] or signature(before) != signature(before, value):
                raise ValueError(f"校订后对象 {before.handle} 的尺寸、编号或文字未通过复核。")
            if math.dist(ent.dxf.insert, before.coord) > 1e-5:
                raise ValueError("文字锚点发生变化。")


def _report(plan, compiled, digest, name):
    return {
        "version": 1,
        "source": plan.source.path.name,
        "copy": name,
        "source_sha256": plan.source.digest,
        "copy_sha256": digest,
        "reference_sha256": plan.reference_digest,
        "source_format": plan.source.version,
        "label_layer": compiled.label_layer,
        "checks": {"source_after": True, "unchanged_ranges": True, "ezdxf_read": True, "dimensions": True},
        "approved": compiled.chosen,
        "label_handles": compiled.labels,
        "skipped": dict(plan.source.skipped),
        "patches": [
            {"offset": p.start, "before_bytes": len(p.old), "after_bytes": len(p.new), "note": p.note}
            for p in compiled.changes
        ],
    }


def store_copy(plan: Plan, approved: dict[str, str], folder: Path, progress=lambda _: None):
    origin = plan.source.path
    folder = Path(folder)
    progress("检查原件指纹和已选改动")
    if file_hash(origin) != plan.source.digest:
        raise ValueError("原图在预览后已修改，请重新分析。")
    if plan.reference and file_hash(plan.reference) != plan.reference_digest:
        raise ValueError("参考明细在分析后已变化，请重新分析。")
    compiled = compile_plan(plan, approved)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".cad-review-", ignore_cleanup_errors=True) as root:
        stage = Path(root) / "copy"
        stage.mkdir()
        out = stage / (origin.stem[:64] + "_校订.dxf")
        progress("按字节校订并对比未修改的部分")
        copy_checked(origin, out, compiled.changes)
        progress("使用独立 DXF 读取器回读并复核尺寸、数量和图层")
        verify(plan, compiled, out)
        digest = file_hash(out)
        progress("写入校订清单及核验记录")
        audit_book(plan, compiled, stage / "校订清单.xlsx", digest)
        (stage / "核验.json").write_text(
            json.dumps(_report(plan, compiled, digest, out.name), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        # 核验记录生成期间也可能发生外部修改，提交整个目录前再复核一次。
        if file_hash(origin) != plan.source.digest:
            raise ValueError("保存期间原件已改变，已放弃副本。")
        if plan.reference and file_hash(plan.reference) != plan.reference_digest:
            raise ValueError("参考明细在保存时发生变化。")
        for i in range(1, 10000):
            target = folder / (origin.stem[:64] + "_校订结果" + (f"_{i}" if i > 1 else ""))
            if target.exists():
                continue
            try:
                stage.rename(target)
                return target / out.name
            except FileExistsError:
                pass
        raise FileExistsError("已经存在过多同名结果，请更换输出文件夹。")
