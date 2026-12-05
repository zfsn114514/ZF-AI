"""网页语音桥：复用 RealtimeVoiceSession，但不需要真实麦克风。"""
from __future__ import annotations

from types import SimpleNamespace

from nexus_ai.services.webchat.voice_bridge import VoiceBridge


class _Voice:
    def __init__(self, fail: str = "") -> None:
        self.fail = fail
        self.stopped = False
        self.spoken: list[str] = []
        self.on_partial = None
        self.on_final = None
        self.on_error = None

    def start_listening(self, on_partial, on_final, on_error, *, continuous=False, on_level=None):
        if self.fail:
            return self.fail
        self.on_partial, self.on_final, self.on_error = on_partial, on_final, on_error
        if on_level:
            on_level(0.42)
        return "deadbeef"

    def stop_listening(self):
        self.stopped = True

    def stop_speaking(self):
        self.stopped = True

    def speak(self, text, *, on_done=None, on_error=None, **options):
        self.spoken.append(text)
        if on_done:
            on_done()
        return "speak-1"


class _Chat:
    def __init__(self) -> None:
        self.recorded = []

    def get_history(self, cid):
        return []

    def send_message(self, cid, history, text, *, on_chunk=None, on_finished=None, on_error=None, **kwargs):
        if on_chunk:
            on_chunk("你好，")
            on_chunk("我在。")
        if on_finished:
            on_finished(SimpleNamespace(content="你好，我在。"))
        return "gen-1"

    def record_voice_message(self, cid, message, update=False):
        self.recorded.append((cid, message.content, update))

    def cancel_generation(self, generation_id):
        return None


class _Characters:
    def get_character(self, cid):
        if cid != "c1":
            return None
        return SimpleNamespace(
            id="c1", name="小满", voice_name="", voice_rate=None, voice_volume=None
        )


class _Settings:
    def __init__(self, values: dict | None = None) -> None:
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


def _bridge(voice=None, settings=None):
    return VoiceBridge(
        SimpleNamespace(
            characters=_Characters(),
            chat=_Chat(),
            voice=voice or _Voice(),
            settings=settings or _Settings(),
        )
    )


def test_start_listen_reply_and_stop():
    voice = _Voice()
    bridge = _bridge(voice)

    status = bridge.start("c1")
    assert status["running"] is True
    assert status["state"] == "listening"
    assert status["level"] == 0.42

    voice.on_partial("在吗")
    assert bridge.status()["partial"] == "在吗"

    voice.on_final("在吗")
    status = bridge.status()
    roles = [line["role"] for line in status["lines"]]
    assert roles == ["user", "assistant"]
    assert "你好" in status["lines"][-1]["text"]
    assert voice.spoken

    status = bridge.stop()
    assert status["running"] is False
    assert voice.stopped is True


def test_start_rejects_missing_character():
    status = _bridge().start("nope")
    assert status["running"] is False
    assert "不存在" in status["error"]


def test_start_reports_device_error():
    status = _bridge(_Voice(fail="没有可用的麦克风")).start("c1")
    assert status["running"] is False
    assert "麦克风" in status["error"]


def test_status_exposes_speech_mode():
    bridge = _bridge(settings=_Settings({"voice.mode": "turn"}))
    status = bridge.start("c1")
    assert status["mode"] == "turn"
    assert bridge.status()["mode"] == "turn"
