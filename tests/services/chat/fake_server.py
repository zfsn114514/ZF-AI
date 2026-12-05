"""本地假 SSE 服务器（线程内 http.server）。

通过请求体中最后一条 user 消息的前缀选择场景：

* ``normal``      : 正常流式返回 5 个分片（每片间隔 CHUNK_DELAY 秒）
* ``slow``        : 先发 1 片，再挂起 SLOW_HANG 秒（用于取消测试）
* ``stall``       : 响应前先挂起 STALL_SECONDS 秒（首字节超时测试）
* ``flaky``       : 该模型首次请求直接断开连接（重试测试），之后正常
* ``error``       : 先发 1 片，再发 ``event: error``（流中途服务端报错）
* ``thinking_only``: 只发思考过程（``delta.reasoning``）、正文永远为空；
  只有请求带 ``reasoning_effort: "none"`` 时才正常返回正文
  （模拟 Qwen3.5 这类推理模型在 Ollama /v1 上的真实行为）
* ``repeat``      : 先正常说一句，再把同一句连续说 6 遍（正文复读）
* ``repeat_think``: 思考通道里把同一句连续说 8 遍（思考复读）
* ``think_slow``  : 只发思考、慢慢吐（只想不答，思考时长上限测试）

其余场景默认按 ``normal`` 处理。401 场景由 Authorization 头驱动。
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CHUNK_DELAY = 0.015
SLOW_HANG = 30.0
STALL_SECONDS = 3.0

EXPECTED_API_KEY = "test-key"


class FakeSSEState:
    """服务器共享状态（测试可复位/断言）。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.request_count: dict[str, int] = {}
        #: 收到的请求体（按到达顺序），用于断言请求参数
        self.requests: list[dict] = []
        #: 正在处理的请求数与观测到的峰值（验证"同一模型同时只跑一个"）
        self.active = 0
        self.max_active = 0

    def bump(self, key: str) -> int:
        with self.lock:
            self.request_count[key] = self.request_count.get(key, 0) + 1
            return self.request_count[key]

    def enter(self) -> None:
        """进入一个请求（记录并发峰值）。"""
        with self.lock:
            self.active += 1
            if self.active > self.max_active:
                self.max_active = self.active

    def leave(self) -> None:
        """离开一个请求。"""
        with self.lock:
            self.active = max(0, self.active - 1)

    def record(self, payload: dict) -> None:
        with self.lock:
            self.requests.append(payload)

    def reset(self) -> None:
        with self.lock:
            self.request_count.clear()
            self.requests.clear()
            self.active = 0
            self.max_active = 0


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # 由 server 注入
    state: FakeSSEState = None  # type: ignore[assignment]

    def log_message(self, *args) -> None:  # 静音
        pass

    def do_POST(self) -> None:
        self.state.enter()
        try:
            self._handle_post()
        finally:
            self.state.leave()

    def _handle_post(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""

        try:
            payload = json.loads(body.decode("utf-8"))
        except Exception:
            self._json_error(400, "无法解析请求体")
            return

        # --- 鉴权：401 场景 ---
        auth = self.headers.get("Authorization", "")
        if auth != f"Bearer {EXPECTED_API_KEY}":
            self._json_error(401, "Invalid API key")
            return

        model = str(payload.get("model", ""))
        self.state.record(payload)
        last_user = next(
            (m for m in reversed(payload.get("messages", [])) if m.get("role") == "user"),
            {},
        )
        scenario = str(last_user.get("content", "normal"))

        # --- 重试场景：首次请求直接断开连接 ---
        if scenario == "flaky":
            if self.state.bump("flaky") == 1:
                self.close_connection = True
                self.wfile.close()
                return

        try:
            self._stream_response(scenario, payload)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _stream_response(self, scenario: str, payload: dict) -> None:
        self.state.bump(scenario)  # 记录场景请求次数（重试验证用）
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def emit(chunk: str) -> None:
            event = {
                "choices": [{"delta": {"content": chunk}, "index": 0}]
            }
            self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        def emit_error(message: str) -> None:
            """流中途报错（LM Studio / llama.cpp 的 ``event: error`` 形态）。"""
            payload = {"error": {"message": message}}
            self.wfile.write(b"event: error\n")
            self.wfile.write(
                f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
            )
            self.wfile.flush()

        def emit_reasoning(chunk: str) -> None:
            """思考过程（Ollama 在 ``delta.reasoning`` 里给）。"""
            event = {"choices": [{"delta": {"reasoning": chunk}, "index": 0}]}
            self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        chunks = ["你好", "，", "很高", "兴见", "到你"]

        if scenario == "thinking_only":
            no_thinking = str(payload.get("reasoning_effort") or "").lower() == "none"
            if not no_thinking:
                # 推理模型：预算全花在思考上，正文为空
                for thought in ["先把人设过一遍。", "再想想怎么回答。"]:
                    emit_reasoning(thought)
                    import time as _t

                    _t.sleep(CHUNK_DELAY)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return

        if scenario == "stall":
            import time as _t

            _t.sleep(STALL_SECONDS)

        if scenario == "error":
            emit("开头")
            emit_error("Engine protocol predict request returned 500")
            return

        if scenario in ("repeat", "repeat_think", "think_slow", "think_loop"):
            # 退化输出三类：正文复读 / 思考复读 / 只想不答（慢慢想）
            if scenario == "repeat":
                emit("你好呀，今天过得怎么样？")
                for _ in range(6):
                    emit("今天天气不错，适合出去走走。")
                    time.sleep(CHUNK_DELAY)
            elif scenario == "repeat_think":
                for _ in range(8):
                    emit_reasoning("让我再想想这个问题。")
                    time.sleep(CHUNK_DELAY)
            elif scenario == "think_loop":
                # 思考里复读；只有关掉推理（reasoning_effort=none）才正常作答
                no_thinking = str(payload.get("reasoning_effort") or "").lower() == "none"
                if no_thinking:
                    for chunk in chunks:
                        emit(chunk)
                        time.sleep(CHUNK_DELAY)
                else:
                    for _ in range(8):
                        emit_reasoning("让我再想想这个问题。")
                        time.sleep(CHUNK_DELAY)
            else:  # think_slow
                for _ in range(40):
                    emit_reasoning("嗯，我再想想。")
                    time.sleep(0.05)
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return

        if scenario == "slow":
            emit("第一段")
            self.wfile.flush()
            import time as _t

            _t.sleep(SLOW_HANG)  # 测试应在取消后立即断开，不会等满
            emit("第二段")
        else:
            for chunk in chunks:
                emit(chunk)
                import time as _t

                _t.sleep(CHUNK_DELAY)

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def _json_error(self, status: int, message: str) -> None:
        self.close_connection = True
        body = json.dumps({"error": {"message": message}}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)


class FakeSSEServer:
    """线程托管的假 SSE 服务器。"""

    def __init__(self) -> None:
        self.state = FakeSSEState()
        handler = type("BoundHandler", (_Handler,), {"state": self.state})
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, daemon=True, name="fake-sse-server"
        )

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> "FakeSSEServer":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
