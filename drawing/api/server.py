# SPDX-FileCopyrightText: 2026 light675
# SPDX-License-Identifier: Apache-2.0

"""仅监听 127.0.0.1 的本机接口。无登录页、无文件浏览、无跨域资源共享。"""

from __future__ import annotations

import hmac
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from drawing.naming.offline import LocalModel
from drawing.naming.provider import Config

from .protocol import POST_ROUTES, health
from .schema import MAX_BODY, encode
from .worker import failure, isolated

HOST = "127.0.0.1"
DEFAULT_PORT = 8765


class Handler(BaseHTTPRequestHandler):
    server_version = "CAD-Export"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def log_message(self, *_):
        # 不记录请求路径、密钥、文件名或解析内容。
        pass

    def _reply(self, code, payload):
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _error(self, code, message):
        self._reply(*failure(code, message))
        if self.command == "POST":
            self._finish_rejected_post()

    def _finish_rejected_post(self):
        # 请求头和正文可能分开发送。直接关闭仍有入站数据的套接字会使 Windows
        # 客户端在读完错误 JSON 前收到连接重置。先结束发送，再有限地丢弃在途数据。
        try:
            self.connection.shutdown(socket.SHUT_WR)
            remaining = 64 * 1024
            deadline = time.monotonic() + 0.05
            while remaining and (timeout := deadline - time.monotonic()) > 0:
                self.connection.settimeout(timeout)
                block = self.connection.recv(min(remaining, 8192))
                if not block:
                    break
                remaining -= len(block)
        except OSError:
            # 对端已关闭、超时或服务停止，不再尝试发送第二份响应。
            pass

    def _allowed(self):
        port = self.server.server_port
        hosts = self.headers.get_all("Host", [])
        if (
            len(hosts) != 1
            or hosts[0].casefold() not in {f"{HOST}:{port}", f"localhost:{port}"}
            or "Origin" in self.headers
            or "Sec-Fetch-Site" in self.headers
        ):
            self._error(403, "仅接受本机非浏览器请求。")
            return False
        headers = self.headers.get_all("Authorization", [])
        if len(headers) != 1 or not hmac.compare_digest(headers[0].encode("latin1"), self.server.auth):
            self._error(401, "请提供有效的本机 Bearer 令牌。")
            return False
        return True

    def do_GET(self):
        if not self._allowed():
            return
        if self.path == "/v1/health":
            self._reply(200, encode(health(self.server.model)))
        elif self.path == "/v1/openapi.json":
            from .spec import specification

            self._reply(200, encode(specification(self.server.server_port)))
        else:
            self._error(404, "接口路径不存在。")

    def do_POST(self):
        if not self._allowed():
            return
        if self.path not in POST_ROUTES:
            return self._error(404, "接口路径不存在。")
        if self.path == "/v1/names/suggest" and self.server.model is None:
            return self._error(403, "本机接口未启用模型调用。")
        if "Transfer-Encoding" in self.headers or "Content-Encoding" in self.headers:
            return self._error(400, "请使用固定长度的未压缩 JSON。")
        if (
            len(self.headers.get_all("Content-Type", [])) != 1
            or self.headers.get_content_type() != "application/json"
        ):
            return self._error(415, "仅接受 application/json。")
        sizes = self.headers.get_all("Content-Length", [])
        if len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,12}", sizes[0]):
            return self._error(411, "需要有效的 Content-Length。")
        length = int(sizes[0])
        if not 0 < length <= MAX_BODY:
            return self._error(413, "请求体应为 1 字节至 48 MiB。")
        if not self.server.job_lock.acquire(False):
            return self._error(429, "正在处理另一份文件，请稍后提交。")
        try:
            if self.server.stopping.is_set():
                return self._error(503, "服务正在关闭。")
            try:
                payload = self.rfile.read(length)
            except TimeoutError:
                return self._error(408, "请求体读取超时。")
            if len(payload) != length:
                return self._error(400, "请求体长度不符。")
            model = self.server.model if self.path == "/v1/names/suggest" else None
            try:
                response = isolated(
                    self.path,
                    payload,
                    model,
                    self.server.stopping,
                    self.server.job_timeout,
                    self.server.workdir,
                )
            except (OSError, RuntimeError):
                response = failure(500, "本机处理进程启动失败。")
            self._reply(*response)
        finally:
            self.server.job_lock.release()

    def do_OPTIONS(self):
        self._error(403, "本机接口不开放浏览器跨域请求。")


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, port, token, model, timeout, workdir):
        self.auth = ("Bearer " + token).encode("ascii")
        self.job_lock = threading.Lock()
        self.capacity = threading.BoundedSemaphore(12)
        self.stopping = threading.Event()
        self.model = model
        self.job_timeout = timeout
        self.workdir = workdir
        self.clients = set()
        self.client_lock = threading.Lock()
        super().__init__((HOST, port), Handler)

    def process_request(self, request, address):
        if self.stopping.is_set() or not self.capacity.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(15)
        with self.client_lock:
            self.clients.add(request)
        try:
            super().process_request(request, address)
        except Exception:
            self._finished(request)
            self.shutdown_request(request)

    def _finished(self, request):
        with self.client_lock:
            self.clients.discard(request)
        self.capacity.release()

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._finished(request)

    def handle_error(self, request, address):
        # 客户端断开不输出可能含网络或本地路径的堆栈。
        pass

    def disconnect(self):
        with self.client_lock:
            for connection in self.clients:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


class Service:
    """在 CLI 或 Qt 中显式启动，退出调用方时关闭，不注册系统服务。"""

    def __init__(
        self,
        port=DEFAULT_PORT,
        *,
        token=None,
        model: Config | LocalModel | None = None,
        timeout=300,
        workdir=None,
    ):
        if type(port) is not int or port != 0 and not 1024 <= port <= 65535:
            raise ValueError("请选择 1024 至 65535 的本机端口，或用 0 自动分配。")
        if type(timeout) not in (int, float) or not 0 < timeout <= 1800:
            raise ValueError("作业超时应在 0 至 1800 秒之间。")
        if token is None:
            token = secrets.token_urlsafe(32)
        if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9._~-]{24,180}", token):
            raise ValueError("本机令牌应为 24 至 180 个 URL 安全字符。")
        if isinstance(model, LocalModel):
            model.validate()
        elif model:
            model.endpoint()
        self.token = token
        self.port = port
        self.model = model
        self.timeout = timeout
        self.workdir = workdir
        self.server = None
        self.thread = None

    @property
    def url(self):
        return f"http://{HOST}:{self.port}/v1"

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.server is not None:
            raise RuntimeError("接口已经启动。")
        self.server = _Server(self.port, self.token, self.model, self.timeout, self.workdir)
        self.port = self.server.server_port
        self.thread = threading.Thread(
            target=self.server.serve_forever, args=(0.1,), name="CAD-API", daemon=True
        )
        try:
            self.thread.start()
        except Exception:
            self.server.server_close()
            self.server = None
            self.thread = None
            raise
        return self

    def close(self):
        server = self.server
        if server is None:
            return
        server.stopping.set()
        server.shutdown()
        server.disconnect()
        self.thread.join(timeout=2)
        with server.job_lock:
            server.server_close()
        self.server = self.thread = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *_):
        self.close()
