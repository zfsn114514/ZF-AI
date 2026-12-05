"""Explicit launcher for the documented Windows Qwen3-TTS installation."""
from __future__ import annotations

import atexit
import http.client
import json
import socket
import subprocess
import threading
import time
from pathlib import Path

from nexus_ai.core.winproc import hidden_subprocess_kwargs

HOST = "127.0.0.1"
ROOT = Path("C:/AI/TTS")


class QwenLauncher:
    def __init__(self, root=ROOT, *, python=None, port=8890, timeout=60):
        self.root = Path(root)
        self.python = python or self.root / "environment/Scripts/python.exe"
        self.port = port
        self.timeout = timeout
        self._gate = threading.Lock()
        self._closed = threading.Event()
        self._child = None

    def _ready(self):
        # Windows can take several seconds to reject a connection to an unused
        # port. An exclusive bind distinguishes that case from a slow listener.
        with socket.socket() as sock:
            try:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                sock.bind((HOST, self.port))
                return False
            except OSError:
                pass
        conn = http.client.HTTPConnection(HOST, self.port, timeout=.7)
        try:
            conn.request("GET", "/v1/models")
            response = conn.getresponse()
            if response.status == 200:
                payload = json.loads(response.read(65537))
                if isinstance(payload, dict) and any(
                    isinstance(m, dict) and m.get("owned_by") == "qwen3-tts"
                    and m.get("id") in {"qwen3-tts-voicedesign", "qwen3-tts-clone"}
                    for m in (payload.get("data") or [])
                ):
                    return True
        except ConnectionRefusedError:
            return False
        except (OSError, http.client.HTTPException, ValueError, TypeError):
            pass
        finally:
            conn.close()
        raise RuntimeError(f"端口 {self.port} 正被占用或响应异常；请检查端口，不会终止已有进程。")

    def start(self):
        with self._gate:
            if self._closed.is_set():
                raise RuntimeError("启动已取消。")
            if self._ready():
                return f"Qwen3-TTS 已在运行：{HOST}:{self.port}"
            if self._child is not None and self._child.poll() is None:
                raise RuntimeError("已启动的进程暂未响应；请检查本机服务日志，不会重复启动。")
            script = self.root / "server.py"
            for required in (self.python, script):
                if not required.is_file():
                    raise RuntimeError(f"缺少 {required}；请先准备本机 Qwen3-TTS 服务和 Python 环境。")
            try:
                self._child = subprocess.Popen(
                    [str(self.python), str(script), "--host", HOST, "--port", str(self.port)],
                    cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, **hidden_subprocess_kwargs(),
                )
                deadline = time.monotonic() + self.timeout
                while not self._closed.is_set() and time.monotonic() < deadline:
                    code = self._child.poll()
                    if code is not None:
                        raise RuntimeError(f"服务提前退出（代码 {code}）；请检查 Python 依赖及 {self.root / 'logs/server.log'}。")
                    if self._ready():
                        return f"Qwen3-TTS 服务就绪：{HOST}:{self.port}（首次合成时加载模型）"
                    self._closed.wait(.2)
                raise RuntimeError("启动取消或超时；请检查本机服务日志后重试。")
            except Exception:
                self._stop_child()
                raise

    def _stop_child(self):
        child = self._child
        if child is not None and child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
        self._child = None

    def close(self):
        self._closed.set()
        with self._gate:
            self._stop_child()


local_qwen = QwenLauncher()
atexit.register(local_qwen.close)
