"""测试用本地假 Provider API（标准库 http.server，无外部依赖）。

路由：
* OpenAI 兼容：``GET /v1/models``、``POST /v1/chat/completions``
  - ``/v1/forbidden*`` 强制 403；``/v1/broken*`` 强制 503
* Ollama：``GET /api/version``、``GET /api/tags``
* 未匹配路径一律 404

行为控制（``server.behavior`` dict，测试中可随时修改）：
* ``{"models_delay": 1.5}``  /v1/models 延迟响应（模拟慢响应/超时）
* ``{"chat_delay": 1.5}``    /v1/chat/completions 延迟响应
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__all__ = ["FakeProviderServer"]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静默
        return

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _behavior(self) -> dict:
        return getattr(self.server, "behavior", {})

    def _route(self, method: str) -> None:
        path = self.path.rstrip("/").split("?")[0]
        behavior = self._behavior()

        # 认证校验（服务端配置了密钥时校验业务端点）
        auth_key = getattr(self.server, "auth_key", "")
        if auth_key and path in ("/v1/models", "/v1/chat/completions"):
            header = self.headers.get("Authorization", "")
            if header != f"Bearer {auth_key}":
                self._send_json({"error": {"message": "invalid api key"}}, status=401)
                return

        if path.startswith("/v1/forbidden"):
            self._send_json({"error": "forbidden"}, status=403)
            return
        if path.startswith("/v1/broken"):
            self._send_json({"error": "boom"}, status=503)
            return

        if method == "GET" and path == "/v1/models":
            delay = float(behavior.get("models_delay", 0))
            if delay > 0:
                time.sleep(delay)
            self._send_json(
                {"data": [{"id": "fake-mini"}, {"id": "fake-large"}, {"id": "fake-vision"}]}
            )
            return

        if method == "POST" and path == "/v1/chat/completions":
            delay = float(behavior.get("chat_delay", 0))
            if delay > 0:
                time.sleep(delay)
            self._send_json(
                {
                    "id": "chatcmpl-1",
                    "object": "chat.completion",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "pong"},
                            "finish_reason": "stop",
                        }
                    ],
                }
            )
            return

        if method == "GET" and path == "/api/version":
            self._send_json({"version": "0.3.4"})
            return

        if method == "GET" and path == "/api/tags":
            self._send_json({"models": [{"name": "qwen2.5:7b"}, {"name": "llama3.1:8b"}]})
            return

        self._send_json({"error": "not found"}, status=404)

    def do_GET(self):  # noqa: N802
        self._route("GET")

    def do_POST(self):  # noqa: N802
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length:
                self.rfile.read(length)
        except Exception:
            pass
        self._route("POST")


class FakeProviderServer:
    """上下文管理器形式的假 API 服务器。"""

    def __init__(self, auth_key: str = "") -> None:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.httpd.auth_key = auth_key
        self.httpd.behavior: dict = {}
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def behavior(self) -> dict:
        return self.httpd.behavior

    def __enter__(self) -> "FakeProviderServer":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
