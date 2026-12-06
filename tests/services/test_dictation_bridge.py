"""输入框麦克风（DictationBridge）与 /api/v2 听写/朗读路由的契约测试。"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from nexus_ai.services.webchat.dictation_bridge import DictationBridge


class FakeVoice:
    def __init__(self, listen_result: str = "abcd1234") -> None:
        self.listen_result = listen_result
        self.stop_calls = 0
        self.spoken: list[tuple] = []
        self.callbacks = None
        self.available = (True, "")

    def start_listening(self, on_partial, on_final, on_error, *, continuous=False, on_level=None):
        self.callbacks = (on_partial, on_final, on_error, on_level)
        self.continuous = continuous
        return self.listen_result

    def stop_listening(self) -> None:
        self.stop_calls += 1

    def tts_available(self):
        return self.available

    def speak(self, text, *, voice="", rate=0, volume=80):
        self.spoken.append((text, voice, rate, volume))
        return "sp1"


class FakeSettings:
    def __init__(self, values=None) -> None:
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


def make_bridge(listen_result: str = "abcd1234", server=None):
    voice = FakeVoice(listen_result)
    services = SimpleNamespace(voice=voice, settings=FakeSettings(), characters=None)
    return DictationBridge(services, server=server), voice


def test_start_listening_state():
    bridge, voice = make_bridge()
    result = bridge.start()
    assert voice.continuous is False  # 一次性听写，不进入连续通话
    assert result["state"] == "listening"
    assert result["partial"] == ""


def test_partial_then_final_fills_text():
    bridge, voice = make_bridge()
    bridge.start()
    on_partial, on_final, _on_error, _on_level = voice.callbacks
    on_partial("今天")
    assert bridge.status()["partial"] == "今天"
    on_final("今天下午三点开会")
    status = bridge.status()
    assert status["state"] == "done"
    assert status["text"] == "今天下午三点开会"
    assert status["partial"] == ""


def test_punctuation_only_partial_is_ignored():
    bridge, voice = make_bridge()
    bridge.start()
    on_partial, _final, _err, _level = voice.callbacks
    on_partial("...")
    assert bridge.status()["partial"] == ""


def test_stop_marks_done_and_stops_voice():
    bridge, voice = make_bridge()
    bridge.start()
    bridge.stop()
    assert voice.stop_calls == 1
    assert bridge.status()["state"] in ("idle", "done")


def test_start_twice_is_idempotent():
    bridge, voice = make_bridge()
    bridge.start()
    second = bridge.start()
    assert second["state"] == "listening"


def test_busy_when_voice_already_listening():
    bridge, _voice = make_bridge(listen_result="")
    result = bridge.start()
    assert result["state"] == "error"
    assert "占用" in result["error"]


def test_long_chinese_result_is_treated_as_failure_reason():
    reason = "没有找到可用的语音识别模型，请先下载模型放到 cache/models/asr"
    bridge, _voice = make_bridge(listen_result=reason)
    result = bridge.start()
    assert result["state"] == "error"
    assert result["error"] == reason


def test_blocked_by_running_realtime_voice():
    server = SimpleNamespace(
        _voice_bridge=SimpleNamespace(status=lambda: {"running": True})
    )
    bridge, _voice = make_bridge(server=server)
    result = bridge.start()
    assert result["state"] == "error"
    assert "实时语音" in result["error"]


def test_speak_text_uses_character_voice():
    voice = FakeVoice()
    character = SimpleNamespace(voice_name="baotao-clone", voice_rate=5, voice_volume=90)
    chars = SimpleNamespace(get_character=lambda cid: character)
    services = SimpleNamespace(
        voice=voice,
        settings=FakeSettings({"voice.tts_voice": "", "voice.tts_rate": 0, "voice.tts_volume": 80}),
        characters=chars,
    )
    bridge = DictationBridge(services)
    result = bridge.speak_text("你好呀", "c1")
    assert result["ok"] is True
    assert voice.spoken == [("你好呀", "baotao-clone", 5, 90)]


def test_speak_text_reports_tts_unavailable():
    voice = FakeVoice()
    voice.available = (False, "没有可用的朗读引擎")
    services = SimpleNamespace(voice=voice, settings=FakeSettings(), characters=None)
    result = DictationBridge(services).speak_text("你好")
    assert result["ok"] is False
    assert "朗读引擎" in result["error"]


# ----------------------------------------------------------------------
# /api/v2 路由
# ----------------------------------------------------------------------
class FakeHandler:
    def __init__(self, app, body=None) -> None:
        self.app = app
        self.sent: list[tuple[dict, int]] = []
        self._body = body or {}

    def _send_json(self, payload, status=200):
        self.sent.append((payload, status))

    def _read_json(self):
        return self._body


class FakeApp:
    def __init__(self, bridge) -> None:
        self.dictation = bridge
        self._services = SimpleNamespace()


def _dispatch(path, method="POST", body=None):
    bridge, _voice = make_bridge()
    handler = FakeHandler(FakeApp(bridge), body=body)
    from nexus_ai.services.webchat.api_v2 import ApiV2

    handled = ApiV2(handler).dispatch(method, path, {})
    assert handled is True
    return handler.sent[-1]


def test_route_dictate_start():
    payload, status = _dispatch("/api/v2/dictate/start")
    assert status == 200 and payload["ok"] is True
    assert payload["state"] == "listening"


def test_route_dictate_status():
    payload, status = _dispatch("/api/v2/dictate", method="GET")
    assert status == 200 and payload["state"] == "idle"


def test_route_tts_speak():
    payload, status = _dispatch("/api/v2/tts", body={"text": "你好"})
    assert status == 200 and payload["ok"] is True


def test_route_tts_empty_text_is_error():
    payload, status = _dispatch("/api/v2/tts", body={"text": ""})
    assert payload["ok"] is False


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
