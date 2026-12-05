"""``main.py --check-tts`` 的行为：成功 / 不可用 / 启动失败。"""

from __future__ import annotations

from types import SimpleNamespace

import main as entry


class _Voice:
    def __init__(self, *, available=True, start=True, error=None) -> None:
        self.tts_backend_name = "model"
        self._available = available
        self._start = start
        self._error = error
        self.spoken: list[str] = []

    def tts_available(self):
        return (self._available, "" if self._available else "未配置地址")

    def speak(self, text, *, on_done=None, on_error=None, **kwargs):
        self.spoken.append(text)
        if self._error:
            on_error(self._error)
            return ""
        if not self._start:
            return ""
        on_done()
        return "speak-id"


def test_check_tts_success_returns_zero() -> None:
    voice = _Voice()
    services = SimpleNamespace(voice=voice)
    assert entry._run_tts_check(services, "你好") == 0
    assert voice.spoken == ["你好"]


def test_check_tts_unavailable_returns_two() -> None:
    services = SimpleNamespace(voice=_Voice(available=False))
    assert entry._run_tts_check(services, "你好") == 2


def test_check_tts_reports_backend_error() -> None:
    services = SimpleNamespace(voice=_Voice(error="连接失败"))
    assert entry._run_tts_check(services, "你好") == 1


def test_check_tts_without_voice_slot_returns_two() -> None:
    assert entry._run_tts_check(SimpleNamespace(), "你好") == 2
