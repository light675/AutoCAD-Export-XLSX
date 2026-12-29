# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""显式调用的对话接口。补名、需求整理与成品复核共享传输层，各自验证请求和返回数据。"""

from __future__ import annotations

import json
import os
import re
import ssl
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

MAX_BYTES = 1024 * 1024
MAX_BATCH = 24
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class ProviderError(ValueError):
    """可安全显示给操作员的错误，避免输出响应正文、请求头和密钥。"""


@dataclass(frozen=True)
class Config:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    timeout: float = 50.0
    batch: int = 8
    structured: bool = False

    @classmethod
    def environment(cls):
        return cls(
            os.getenv("CAD_EXPORT_AI_BASE_URL", "http://127.0.0.1:8080/v1"),
            os.getenv("CAD_EXPORT_AI_MODEL", ""),
            os.getenv("CAD_EXPORT_AI_KEY", ""),
            structured=os.getenv("CAD_EXPORT_AI_STRUCTURED", "").lower() in ("1", "true", "yes"),
        )

    @property
    def local(self):
        return urlsplit(self.base_url).hostname in LOCAL_HOSTS

    def endpoint(self):
        try:
            parts = urlsplit(self.base_url.strip())
            host = parts.hostname
            port = parts.port
        except ValueError as exc:
            raise ProviderError("AI 接口地址不正确。") from exc
        if not host or parts.scheme not in ("https", "http") or port == 0:
            raise ProviderError("请输入完整的 AI 接口地址。")
        if parts.scheme == "http" and host not in LOCAL_HOSTS:
            raise ProviderError("远程 AI 必须使用 HTTPS。仅本机回环地址允许 HTTP。")
        if (
            parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or re.search(r"[\x00-\x20\\]", self.base_url)
            or "%" in parts.netloc
        ):
            raise ProviderError("接口地址不能含凭证、参数、片段、空格或反斜杠。")
        if not self.model.strip() or len(self.model) > 180 or any(ord(c) < 32 for c in self.model):
            raise ProviderError("请填写有效的模型名称。")
        if not self.api_key.isascii() or any(
            c.isspace() or ord(c) < 33 or ord(c) > 126 for c in self.api_key
        ):
            raise ProviderError("请检查密钥格式，密钥不能含空格或换行。")
        if (
            type(self.timeout) not in (int, float)
            or not 1 <= self.timeout <= 300
            or type(self.batch) is not int
            or not 1 <= self.batch <= MAX_BATCH
        ):
            raise ProviderError("超时或分批大小超出范围。")
        path = parts.path.rstrip("/")
        if not path:
            path = "/v1"
        if not path.endswith("/chat/completions"):
            path += "/chat/completions"
        return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError("AI 接口发生重定向。为保护密钥，本次连接已停止。")


def _prepare(config: Config, body: dict):
    """同步工具和可取消的设计对话共用同一组地址、密钥及请求限制。"""
    endpoint = config.endpoint()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "CAD-Export/2.0",
    }
    if config.api_key:
        headers["Authorization"] = "Bearer " + config.api_key
    if body.get("model") != config.model or body.get("stream") is not False:
        raise ProviderError("模型或请求类型与本次配置不同。")
    raw = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ProviderError("本次请求过大，请缩小范围。")
    return endpoint, headers, raw


async def post_json_async(config: Config, body: dict) -> bytes:
    """会话取消时退出请求上下文，关闭连接。回环服务始终直连，禁止跟随重定向。"""
    import asyncio

    import httpx2

    endpoint, headers, raw = _prepare(config, body)
    headers["Accept-Encoding"] = "identity"
    try:
        async with (
            asyncio.timeout(config.timeout),
            httpx2.AsyncClient(
                verify=ssl.create_default_context(),
                trust_env=not config.local,
                follow_redirects=False,
                timeout=config.timeout,
            ) as client,
            client.stream("POST", endpoint, headers=headers, content=raw) as response,
        ):
            if 300 <= response.status_code < 400:
                raise ProviderError("AI 接口发生重定向。为保护密钥，本次连接已停止。")
            if response.status_code != 200:
                raise ProviderError(f"AI 服务返回 HTTP {response.status_code}，请检查模型名称、密钥和接口地址。")
            payload = bytearray()
            async for chunk in response.aiter_raw():
                if len(payload) + len(chunk) > MAX_BYTES:
                    raise ProviderError("AI 响应过大，已丢弃。")
                payload.extend(chunk)
            return bytes(payload)
    except (TimeoutError, OSError, httpx2.HTTPError, httpx2.InvalidURL) as exc:
        raise ProviderError("AI 服务无法连接、超时或证书不受信任。已保留本地建议。") from exc


def post_json(config: Config, body: dict) -> bytes:
    """只发送调用方明确构造的请求。地址和凭据只能来自配置。"""
    endpoint, headers, raw = _prepare(config, body)
    request = Request(endpoint, data=raw, headers=headers, method="POST")
    handlers = [_NoRedirect(), HTTPSHandler(context=ssl.create_default_context())]
    if config.local:
        handlers.append(ProxyHandler({}))
    opener = build_opener(*handlers)
    try:
        with opener.open(request, timeout=config.timeout) as response:
            payload = response.read(MAX_BYTES + 1)
    except HTTPError as exc:
        exc.close()
        raise ProviderError(f"AI 服务返回 HTTP {exc.code}，请检查模型名称、密钥和接口地址。") from None
    except (TimeoutError, URLError, HTTPException, OSError) as exc:
        raise ProviderError("AI 服务无法连接、超时或证书不受信任。已保留本地建议。") from exc
    if len(payload) > MAX_BYTES:
        raise ProviderError("AI 响应过大，已丢弃。")
    return payload


def completion_json(payload):
    """兼容对话接口的 JSON 对象、单个代码块和独立思考标签。"""
    try:
        response = json.loads(payload)
        text = response["choices"][0]["message"]["content"]
        if not isinstance(text, str):
            raise ValueError()
        text = re.sub(r"^\s*<think>.*?</think>\s*", "", text, count=1, flags=re.DOTALL)
        block = re.fullmatch(
            r"\s*" + chr(96) * 3 + r"(?:json)?\s*(.*?)\s*" + chr(96) * 3 + r"\s*",
            text,
            flags=re.DOTALL | re.IGNORECASE,
        )
        data = json.loads(block[1] if block else text)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, TypeError, KeyError, IndexError, RecursionError) as exc:
        raise ProviderError("AI 返回格式异常。已丢弃本批结果。") from exc


def complete(config: Config, instruction, text, schema_name, schema):
    """不启用工具调用。调用方需在界面展示将发送的数据并得到本次同意。"""
    body = {
        "model": config.model,
        "temperature": 0,
        "stream": False,
        "messages": [{"role": "system", "content": instruction}, {"role": "user", "content": text}],
    }
    if config.structured:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": schema_name, "strict": True, "schema": schema},
        }
    return completion_json(post_json(config, body))
