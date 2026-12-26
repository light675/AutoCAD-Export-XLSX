# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""用户主动选择后下载可选离线包。仅使用固定版本和摘要，不接受文件提供的网址。"""

from __future__ import annotations

import hashlib
import io
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

from drawing.files import publish_copy

from .provider import ProviderError

MIB = 1024 * 1024


@dataclass(frozen=True)
class Resource:
    name: str
    url: str
    size: int
    sha256: str


ENGINE = Resource(
    "llama-b13721-bin-win-cpu-x64.zip",
    "https://github.com/ggml-org/llama.cpp/releases/download/b13721/llama-b13721-bin-win-cpu-x64.zip",
    27791359,
    "70a96c31253011ed1950834ecb530e59a69054539a57d09ac87f83ca1ceea9a4",
)
WEIGHTS = Resource(
    "Qwen3-0.6B-Q8_0.gguf",
    "https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/resolve/23749fefcc72300e3a2ad315e1317431b06b590a/"
    "Qwen3-0.6B-Q8_0.gguf",
    639446688,
    "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031",
)
RESOURCES = (ENGINE, WEIGHTS)


def default_dir() -> Path:
    base = (
        Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
    )
    return Path(os.getenv("CAD_EXPORT_LOCAL_AI") or base / "离线补名").absolute()


def present(folder: Path):
    try:
        return all(
            (folder / f.name).is_file() and (folder / f.name).stat().st_size == f.size for f in RESOURCES
        )
    except OSError:
        return False


class Cancelled(Exception):
    """用户主动取消，此时不提交任何建议。"""


def check_cancel(cancel):
    if cancel():
        raise Cancelled()


def _stream(src, resource, dest, progress, cancel, action):
    digest = hashlib.sha256()
    size = 0
    prefix = f"{action} {resource.name}"
    while True:
        check_cancel(cancel)
        block = src.read(MIB)
        if not block:
            break
        size += len(block)
        if size > resource.size:
            break
        if dest is not None:
            dest.write(block)
        digest.update(block)
        if size % (8 * MIB) == 0 or size == resource.size:
            progress(prefix, size, resource.size)
    if size != resource.size or digest.hexdigest() != resource.sha256:
        raise ProviderError(
            f"{resource.name} 大小或校验值与指定版本不符，未启用。请选择其他目录或重新下载原版文件。"
        )


def verify(folder: Path, resource: Resource, progress, cancel, *, read=False):
    path = folder / resource.name
    if not path.is_file():
        raise ProviderError(f"模型目录中没有 {resource.name}，请先准备离线文件。")
    received = io.BytesIO() if read else None
    with path.open("rb") as src:
        _stream(src, resource, received, progress, cancel, "校验")
    return received.getvalue() if read else None


class _SecureRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ProviderError("模型下载需要 HTTPS 连接。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def prepare(folder: Path, progress, cancel):
    """仅供明确的下载动作。保留同名文件，校验通过后才将新资源移出暂存区。"""
    folder = Path(folder)
    opener = build_opener(_SecureRedirects())
    for item in RESOURCES:
        check_cancel(cancel)
        path = folder / item.name
        if path.exists():
            verify(folder, item, progress, cancel)
            continue
        progress(f"正在连接 {urlsplit(item.url).hostname}", 0, item.size)

        def write(target, asset=item):
            request = Request(asset.url, headers={"User-Agent": "CAD-Export-XLSX/2.0"})
            try:
                with opener.open(request, timeout=15) as incoming, target.open("xb") as dest:
                    _stream(incoming, asset, dest, progress, cancel, "下载")
            except OSError as exc:
                raise ProviderError(
                    f"无法获取 {asset.name}。请检查网络和可用空间，也可将官方原文件复制到选择的目录。"
                ) from exc

        saved = publish_copy(path, write)
        if saved != path:
            verify(folder, item, progress, cancel)
    return folder


def extract(folder, work, progress, cancel):
    """只解压刚校验过的内存字节。忽略服务器、转换程序和其他非推理文件。"""
    data = verify(folder, ENGINE, progress, cancel, read=True)
    verify(folder, WEIGHTS, progress, cancel)
    with ZipFile(io.BytesIO(data)) as z:
        for name in z.namelist():
            check_cancel(cancel)
            if re.fullmatch(
                r"(?:ggml(?:-base|-cpu-[\w-]+)?|libomp|llama(?:-common|-completion-impl)?|mtmd)\.dll|llama-completion\.exe",
                name,
            ):
                (work / name).write_bytes(z.read(name))
    return work / "llama-completion.exe", folder / WEIGHTS.name
