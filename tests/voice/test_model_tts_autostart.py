"""模型语音服务"自动拉起"的行为。

场景：用户的语音模型是个**自己起的服务**（要单独的 Python 环境、要占显存），
每次手动开窗口太痛苦。配置里给出启动命令后，Nexus 在后台无窗口拉起它。
"""
from __future__ import annotations

import socket
import sys
import time

import pytest

from nexus_ai.services.voice.tts import (
    ModelTTSBackend,
    ModelTTSConfig,
    create_tts_from_settings,
    TTSUnavailableError,
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _Settings:
    def __init__(self, data: dict) -> None:
        self._data = data

    def get(self, key, default=None):
        return self._data.get(key, default)


class TestConfig:
    def test_start_command_defaults_to_empty(self):
        assert ModelTTSConfig().start_command == ""

    def test_start_command_is_read_from_settings(self):
        backend = create_tts_from_settings(
            _Settings(
                {
                    "voice.tts_backend": "model",
                    "voice.tts_api_base": "http://127.0.0.1:8890/v1",
                    "voice.tts_model": "qwen3-tts-voicedesign",
                    "voice.tts_voice": "baotao",
                    "voice.tts_local_server": "python server.py --port 8890",
                }
            )
        )
        assert isinstance(backend, ModelTTSBackend)
        assert backend.config.start_command == "python server.py --port 8890"
        assert backend.config.default_voice == "baotao"


class TestEnsureLocalService:
    def test_without_command_returns_false(self):
        backend = ModelTTSBackend(
            ModelTTSConfig(base_url="http://127.0.0.1:9/v1")
        )
        assert backend.ensure_local_service() is False

    def test_bad_command_does_not_raise(self):
        backend = ModelTTSBackend(
            ModelTTSConfig(
                base_url="http://127.0.0.1:9/v1",
                start_command="definitely-not-a-real-binary-xyz --serve",
                start_timeout_s=2.0,
            )
        )
        assert backend.ensure_local_service() is False

    def test_starts_the_service_and_detects_it(self):
        """给一条真的能起服务的命令，后端应当把它拉起来并探测到。"""
        port = _free_port()
        command = f'"{sys.executable}" -m http.server {port}'
        backend = ModelTTSBackend(
            ModelTTSConfig(
                base_url=f"http://127.0.0.1:{port}/v1",
                start_command=command,
                start_timeout_s=25.0,
            )
        )
        try:
            assert backend.ensure_local_service() is True
            assert backend._started_process is not None
        finally:
            process = backend._started_process
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    pass


class TestSynthesizeWithoutService:
    def test_missing_service_raises_readable_error(self):
        backend = ModelTTSBackend(
            ModelTTSConfig(base_url="http://127.0.0.1:9/v1", timeout_s=3.0)
        )
        with pytest.raises(TTSUnavailableError) as excinfo:
            list(backend.synthesize("你好"))
        assert "连接模型语音服务失败" in str(excinfo.value)
