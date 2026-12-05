"""本地假 LM Studio 服务（OpenAI 兼容协议）。

LM Studio 的本地推理服务对外就是 OpenAI 兼容接口：
* ``GET  /v1/models``          —— 模型列表
* ``POST /v1/chat/completions`` —— 对话（支持 ``stream=true`` 的 SSE）

本假服务器实现这两个端点，并记录收到的请求，供测试断言
「哪个角色用了哪个模型」「system prompt 里有没有记忆与人格」。
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CHUNK_DELAY = 0.005


class FakeLMStudioState:
    """服务器共享状态：收到的请求 + 提供的模型列表。"""

    def __init__(self, models: list[str] | None = None) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.models = list(models or ["local-model-a", "local-model-b"])
        self.reply = "收到，这是来自本地模型的回复。"

    def record(self, payload: dict) -> None:
        with self.lock:
            self.requests.append(payload)

    def last_request(self) -> dict | None:
        with self.lock:
            return self.requests[-1] if self.requests else None

    def models_used(self) -> list[str]:
        with self.lock:
            return [str(r.get("model", "")) for r in self.requests]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: FakeLMStudioState = None  # type: ignore[assignment]

    def log_message(self, *args) -> None:  # 静音
        pass

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/").endswith("/models"):
            body = json.dumps(
                {"object": "list", "data": [{"id": m, "object": "model"} for m in self.state.models]}
            ).encode("utf-8")
            self._send(200, body, "application/json")
            return
        self._send(404, b'{"error":"not found"}', "application/json")

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send(400, b'{"error":"bad json"}', "application/json")
            return
        self.state.record(payload)

        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send(404, b'{"error":"not found"}', "application/json")
            return

        if payload.get("stream"):
            self._send_stream(str(self.state.reply))
            return
        body = json.dumps(
            {
                "id": "chatcmpl-fake",
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": str(self.state.reply)},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
            }
        ).encode("utf-8")
        self._send(200, body, "application/json")

    def _send_stream(self, text: str) -> None:
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        for chunk in text:
            event = {"choices": [{"delta": {"content": chunk}, "index": 0}]}
            try:
                self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ValueError):
                return
            time.sleep(CHUNK_DELAY)
        try:
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ValueError):
            pass

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


class FakeLMStudio:
    """线程托管的假 LM Studio 服务。"""

    def __init__(self, models: list[str] | None = None) -> None:
        self.state = FakeLMStudioState(models)
        handler = type("BoundHandler", (_Handler,), {"state": self.state})
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> "FakeLMStudio":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
