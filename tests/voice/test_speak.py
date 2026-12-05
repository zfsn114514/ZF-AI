"""自动朗读（speak）闭环测试：切句、边合成边播放、barge-in、不可用降级。"""

from __future__ import annotations

import threading
import time

from tests.voice.support import FakePlayer, FakeTTSBackend

from nexus_ai.services.voice.service import VoiceServiceImpl
from nexus_ai.services.voice.tts import split_sentences


class TestSplitSentences:
    def test_splits_on_chinese_punctuation(self):
        assert split_sentences("你好。今天怎么样？") == ["你好。", "今天怎么样？"]

    def test_splits_on_english_punctuation(self):
        assert split_sentences("Hello there. How are you?") == [
            "Hello there.",
            "How are you?",
        ]

    def test_long_sentence_is_chunked(self):
        parts = split_sentences("啊" * 400)
        assert len(parts) > 1
        assert all(len(p) <= 180 for p in parts)

    def test_empty_text(self):
        assert split_sentences("") == []
        assert split_sentences("   ") == []


class TestSpeak:
    def test_missing_audio_never_confirms_playback(self):
        from nexus_ai.services.voice.player import NullPlayer
        for player, volume, empty in [(NullPlayer(), 80, False), (FakePlayer(), 0, False),
                                      (FakePlayer(), 80, True)]:
            backend = FakeTTSBackend()
            if empty:
                backend.synthesize = lambda *args: iter(())
            service = VoiceServiceImpl(tts_backend=backend, player=player)
            ended = threading.Event()
            errors = []
            service.speak("不能确认。", volume=volume, on_done=ended.set,
                          on_error=lambda msg: (errors.append(msg), ended.set()))
            assert ended.wait(2) and errors

    def test_speak_returns_id_and_reports_state(self):
        tts = FakeTTSBackend()
        player = FakePlayer()
        service = VoiceServiceImpl(tts_backend=tts, player=player)

        done = threading.Event()
        speak_id = service.speak("你好。今天天气不错。", on_done=done.set)
        assert speak_id
        assert done.wait(5.0)
        assert not service.is_speaking
        # 长文本按标点切句，逐句合成
        assert len(tts.calls) == 2
        assert len(player.played) == 2

    def test_speak_does_not_block_caller(self):
        tts = FakeTTSBackend(delay_s=0.3)
        service = VoiceServiceImpl(tts_backend=tts, player=FakePlayer())
        started = time.perf_counter()
        service.speak("慢慢说。")
        elapsed = time.perf_counter() - started
        assert elapsed < 0.2, "speak() 必须立即返回，播放在后台线程"
        service.stop_speaking()

    def test_barge_in_stops_previous_speech(self):
        tts = FakeTTSBackend(delay_s=0.5)
        player = FakePlayer()
        service = VoiceServiceImpl(tts_backend=tts, player=player)

        first = service.speak("第一段很长的话。")
        assert first
        assert service.is_speaking
        second = service.speak("第二段。")
        assert second != first
        # 打断会调用播放器 stop
        deadline = time.monotonic() + 3.0
        while player.stopped == 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert player.stopped >= 1
        service.stop_speaking()

    def test_stop_speaking_interrupts_playback(self):
        tts = FakeTTSBackend(delay_s=0.4)
        player = FakePlayer()
        service = VoiceServiceImpl(tts_backend=tts, player=player)
        service.speak("长句子。")
        service.stop_speaking()
        assert player.stopped >= 1
        deadline = time.monotonic() + 3.0
        while service.is_speaking and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not service.is_speaking

    def test_unavailable_tts_reports_error_immediately(self):
        tts = FakeTTSBackend(available=False, reason="没有语音引擎")
        service = VoiceServiceImpl(tts_backend=tts, player=FakePlayer())

        errors: list[str] = []
        started = time.perf_counter()
        speak_id = service.speak("你好。", on_error=errors.append)
        elapsed = time.perf_counter() - started

        assert elapsed < 0.2, "TTS 不可用时必须立即返回，不阻塞"
        assert speak_id == ""
        assert errors and "没有语音引擎" in errors[0]
        assert not service.is_speaking

    def test_empty_text_is_noop(self):
        tts = FakeTTSBackend()
        service = VoiceServiceImpl(tts_backend=tts, player=FakePlayer())
        assert service.speak("") == ""
        assert service.speak("   ") == ""
        assert tts.calls == []

    def test_unavailable_player_reports_error(self):
        tts = FakeTTSBackend()
        player = FakePlayer(available=False, reason="没有输出设备")
        service = VoiceServiceImpl(tts_backend=tts, player=player)
        errors: list[str] = []
        assert service.speak("你好。", on_error=errors.append) == ""
        assert errors and "没有输出设备" in errors[0]


if __name__ == "__main__":
    import pytest

    pytest.main([__file__])
