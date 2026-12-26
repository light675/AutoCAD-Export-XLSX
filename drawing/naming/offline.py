# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""可选的本机补名。每次请求单独运行 CPU 模型，无常驻服务、端口或外部 API 密钥。"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .offline_assets import check_cancel, default_dir, extract, present
from .provider import ProviderError, validate_rows
from .terms import TERMS
from .types import Suggestion

BATCH = 12
LIMIT = 240
UNKNOWN = "待核"
SYSTEM = "为柜体下料表逐行补名。必须优先复用线索里的板件名。没有板件名时，结合尺寸与加工线索推断。不能判断填写待核。只输出JSON对象。"
# 仅作低置信候选，不能用作自动采纳依据。工艺可约束候选类别，不能证明板件用途。
EVIDENCE = (
    ({"铰杯", "杯孔", "铰链"}, {"门板"}),
    ({"拉手"}, {"门板", "抽屉面板"}),
    ({"导轨", "滑轨"}, {"抽屉侧板", "侧板", "左侧板", "右侧板", "抽屉底板"}),
    ({"层板托", "层板钉"}, {"侧板", "左侧板", "右侧板", "竖隔板", "活动层板", "层板"}),
    ({"弧形"}, {"弧板", "饰面板", "护墙板"}),
    ({"灯带"}, {"灯槽板", "顶板", "层板", "横板"}),
)


@dataclass(frozen=True)
class LocalModel:
    """服务端选择的模型目录。请求正文不能指定目录或执行程序。"""

    folder: Path
    stop_event: object = None

    @classmethod
    def environment(cls):
        return cls(default_dir())

    def validate(self):
        if os.name != "nt" or not present(self.folder):
            raise ProviderError("请先在「智能补名」准备默认目录的离线包，或指定 CAD_EXPORT_LOCAL_AI。")

    def suggest(self, rows):
        cancelled = self.stop_event.is_set if self.stop_event is not None else lambda: False
        return infer(self.folder, rows, cancel=cancelled)


def choices(row):
    hints = set(row["hints"])
    labels = hints & TERMS.keys()
    if labels:
        # 文字中多个不同名称不能仅凭尺寸分配给某行。
        names = [x for x in labels if not any(x != y and y.endswith(x) for y in labels)]
        return names if len(names) == 1 else []
    allowed = None
    for features, possible in EVIDENCE:
        if hints & features:
            allowed = possible if allowed is None else allowed & possible
    return sorted(allowed or ())


def _instruction(rows):
    data = {r["id"]: {"尺寸": r["mm"], "数量": r["qty"], "线索": r["hints"]} for r in rows}
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": list(data),
        "properties": {r["id"]: {"type": "string", "enum": [*choices(r), UNKNOWN]} for r in rows},
    }
    prompt = (
        "可选名称："
        + "、".join(TERMS)
        + "\n工艺参考：门板常有铰链和拉手，抽屉件常有导轨。层板可活动或固定，背板通常较薄。仅有尺寸不能确定部件。\n输入："
        + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        + "\n补充每行的名称。每行使用输入中的行号作为键，选择最合适的候选名称为值。输出对应的名称字典即可。"
    )
    return prompt, schema


def _unique(pairs):
    data = dict(pairs)
    if len(pairs) != len(data):
        raise ValueError("重复行号")
    return data


def _parse(raw, rows):
    try:
        data = json.loads(
            raw.decode("utf8").strip().removesuffix("[end of text]").strip(), object_pairs_hook=_unique
        )
        if not isinstance(data, dict) or data.keys() != {r["id"] for r in rows}:
            raise ValueError("行号不符")
        result = {}
        for r in rows:
            key = r["id"]
            text = data[key]
            if text == UNKNOWN:
                continue
            if not isinstance(text, str) or text not in choices(r):
                raise ValueError("候选不匹配")
            reason = (
                "本机 Qwen3 按尺寸、数量和词表生成。线索为 "
                + "、".join(r["hints"])
                + "。请对照原图，不自动采纳。"
            )
            result[key] = Suggestion(key, text, 0, "本机 AI", reason)
        return result
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ProviderError("本机模型未完整返回匹配的名称。未采纳本轮结果，请缩小范围。") from exc


def _command(exe, model, work):
    return [
        str(exe),
        "-m",
        str(model),
        "--offline",
        "--simple-io",
        "--no-display-prompt",
        "--color",
        "off",
        "--no-escape",
        "--no-perf",
        "--no-warmup",
        "--temp",
        "0",
        "-t",
        "4",
        "-tb",
        "4",
        "-c",
        "4096",
        "-n",
        "500",
        "-jf",
        str(work / "schema.json"),
        "-sysf",
        str(work / "system.txt"),
        "-f",
        str(work / "input.txt"),
        "--conversation",
        "--single-turn",
        "--reasoning",
        "off",
    ]


def _execute(exe, model, work, rows, cancel):
    prompt, schema = _instruction(rows)
    for path, content in (
        ("system.txt", SYSTEM),
        ("input.txt", prompt),
        ("schema.json", json.dumps(schema, ensure_ascii=False)),
    ):
        (work / path).write_text(content, encoding="utf-8")
    # 不把登录密钥、其他模型参数或搜索路径传给子进程。
    env = {name: os.environ[name] for name in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if name in os.environ}
    env.update(TEMP=str(work), TMP=str(work))
    check_cancel(cancel)
    deadline = time.monotonic() + 150
    with subprocess.Popen(
        _command(exe, model, work),
        cwd=work,
        env=env,
        creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            while True:
                check_cancel(cancel)
                if time.monotonic() > deadline:
                    raise ProviderError("本机模型处理超时，请缩小选择范围。")
                try:
                    output, _ = proc.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if proc.returncode:
                raise ProviderError("本机推理未完成，请核对可用内存与 CPU 兼容性，或改用已配置的服务。")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    return _parse(output, rows)


def infer(folder: Path, rows: list[dict], progress=lambda *args: None, cancel=lambda: False):
    """仅处理与外部 API 相同的受限数据，取消或出错时不交付半批结果。"""
    if os.name != "nt":
        raise ProviderError("可选本机模型包适用于 Windows x64。")
    validate_rows(rows)
    if len(rows) > LIMIT:
        raise ProviderError("本机推理一次最多处理 240 行。")
    selected = [r for r in rows if choices(r)]
    if not selected:
        return {}
    result = {}
    with tempfile.TemporaryDirectory(prefix="cad-infer-") as temp:
        work = Path(temp).absolute()
        exe, model = extract(Path(folder).absolute(), work, progress, cancel)
        for i in range(0, len(selected), BATCH):
            batch = selected[i : i + BATCH]
            progress(f"本机补名 · 第 {i + 1} 至 {i + len(batch)} 行", i, len(selected))
            result.update(_execute(exe, model, work, batch, cancel))
        check_cancel(cancel)
    return result
