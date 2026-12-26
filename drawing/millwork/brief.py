# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""需求书结构检查。缺项须由用户或对话补齐，不按行业经验补造尺寸。"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field

from quote_data import number

from .fields import INDEX, MAX_ROWS, PROJECT, SECTIONS, VERSION, Field, template


@dataclass(frozen=True)
class Issue:
    field: str
    message: str
    level: str = "缺项"


@dataclass
class Brief:
    data: dict = field(default_factory=template)
    issues: list[Issue] = field(default_factory=list)

    @property
    def digest(self):
        raw = json.dumps(
            self.data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @property
    def ready(self):
        return not any(i.level != "提示" for i in self.issues)

    def summary(self):
        return {
            "brief_id": self.digest,
            "ready_for_sample": self.ready,
            "counts": {k: len(self.data[k]) for k in INDEX if k != "project"},
            "issues": [asdict(i) for i in self.issues],
        }

    def require(self):
        if not self.ready:
            failures = [i for i in self.issues if i.level != "提示"]
            desc = "\n".join(f"{i.field}  {i.message}" for i in failures[:12])
            raise ValueError(f"需求书还有 {len(failures)} 处待处理。\n" + desc)


def _read(f: Field, value):
    if value is None or value == "":
        return None
    if type(value) not in (int, float, str):
        raise ValueError("请提供文字或数值")
    text = str(value).strip()
    if text in ("", "待填写", "待确认", "点击填写", "请选择"):
        return None
    if len(text) > (500 if f.key in {"notes", "finish"} else 80) or re.search(
        r"[\x00-\x08\x0b-\x1f\ud800-\udfff\ufffe\uffff]", text
    ):
        raise ValueError("内容过长或含异常字符")
    if f.kind == "text":
        return " ".join(text.split())
    if f.kind == "choice":
        if text not in f.choices:
            raise ValueError("请选择" + "、".join(f.choices))
        return text
    text = unicodedata.normalize("NFKC", text)
    if f.kind == "id":
        value = text.upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9_-]{0,14}", value):
            raise ValueError("请用字母开头的短编号，可含数字、下划线、短横线")
        return value
    if f.kind == "count":
        if not text.isascii() or not re.fullmatch(r"\d{1,3}", text) or int(text) > 100:
            raise ValueError("请填写 0 至 100 的整数")
        return int(text)
    n = number(text, dim=True)
    if n is None or not 0 <= n <= 100000:
        raise ValueError("请填写 0 至 100000 毫米之间的长度")
    if not n and f.key not in ("x", "z", "gap", "back", "margin"):
        raise ValueError("尺寸必须大于 0")
    if abs(n - round(n, 3)) > 0.0000001:
        raise ValueError("毫米尺寸最多填三位小数")
    return round(n, 3)


def read(payload: dict) -> Brief:
    if not isinstance(payload, dict):
        raise ValueError("需求书需要包含项目和分区的对象。")
    if payload.get("version", VERSION) != VERSION:
        raise ValueError("需求书版本不受支持，请从应用导出最新模板。")
    brief = Brief()
    out = brief.data
    seen = set()
    for key in payload.keys() - INDEX.keys() - {"version"}:
        brief.issues.append(Issue(str(key)[:50], "未识别的分组，请核查名称", "格式"))
    for section in SECTIONS:
        data = payload.get(section.key, {} if section is PROJECT else [])
        rows = [data] if section is PROJECT else data
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise ValueError(f"{section.title}需要列表，最多 {MAX_ROWS} 行。")
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(f"{section.title}第 {i + 1} 行不是有效记录。")
            if section is not PROJECT and not any(v is not None and str(v).strip() for v in row.values()):
                continue
            position = section.key if section is PROJECT else f"{section.key}[{i}]"
            label = section.title if section is PROJECT else f"{section.title}第 {i + 1} 行"
            for key in row.keys() - set(section.names()):
                brief.issues.append(Issue(position + "." + str(key)[:50], label + "中有未识别的字段", "格式"))
            result = {}
            for f in section.fields:
                try:
                    value = _read(f, row.get(f.key))
                except ValueError as exc:
                    brief.issues.append(
                        Issue(position + "." + f.key, label + "的" + f.title + "需核对。" + str(exc), "格式")
                    )
                    continue
                if value is None:
                    if f.required:
                        brief.issues.append(Issue(position + "." + f.key, label + "还需要填写" + f.title))
                else:
                    result[f.key] = value
            if section is PROJECT:
                out[section.key] = result
            else:
                if "id" in result:
                    name = result["id"]
                    if name in seen:
                        brief.issues.append(
                            Issue(position + ".id", label + "的编号 " + name + " 重复", "冲突")
                        )
                    seen.add(name)
                out[section.key].append(result)
    walls = {r["id"] for r in out["walls"] if "id" in r}
    if not out["walls"]:
        brief.issues.append(Issue("walls", "请至少填写一面墙的信息"))
    if not any(out[k] for k in ("cladding", "casings", "cabinets")):
        brief.issues.append(Issue("components", "请至少提供一个护墙板区域、一套门套或一个柜体"))
    for section in SECTIONS[2:]:
        for i, r in enumerate(out[section.key]):
            if r.get("wall") and r["wall"] not in walls:
                brief.issues.append(
                    Issue(
                        f"{section.key}[{i}].wall",
                        section.title + "所引用墙号 " + r["wall"] + " 不存在",
                        "冲突",
                    )
                )
    return brief
