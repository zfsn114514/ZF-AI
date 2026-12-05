"""麦克风电平的完整链路：采集帧 → RMS → 界面语音球。

背景：实时语音页的语音球一直**没有**电平指示——``level_changed`` 信号
声明了却从未被 emit，``voice_page.set_level()`` 也没有人调用。
上一轮报告里写的"用识别文本长度近似"其实并不成立（那条路径根本没接）。

现在改为从**采集帧直接算 RMS**（真实反映麦克风收到多少声音）。
"""
from __future__ import annotations

import threading
import time

import pytest

from nexus_ai.services.voice.audio_utils import frame_level, rms, sine
from nexus_ai.services.voice.realtime import RealtimeCallbacks, RealtimeVoiceSession


class TestFrameLevel:
    def test_silence_is_zero(self):
        assert frame_level([0.0] * 160) == 0.0

    def test_louder_is_louder(self):
        quiet = frame_level(sine(440, 0.05, amplitude=0.05))
        loud = frame_level(sine(440, 0.05, amplitude=0.4))
        assert 0.0 <= quiet < loud <= 1.0

    def test_bounded(self):
        assert frame_level(sine(440, 0.05, amplitude=5.0)) == 1.0

    def test_empty_frame(self):
        assert frame_level([]) == 0.0

    def test_matches_rms_ordering(self):
        frame = sine(440, 0.05, amplitude=0.2)
        assert frame_level(frame) > 0.0
        assert rms(frame) > 0.0


class TestVoiceServiceEmitsLevel:
    def test_level_is_emitted_while_listening(self):
        """采集到声音时，服务层要把 0..1 的电平回调出去。"""
        from support import ScriptedBackend, make_service

        pcm = sine(440, 1.0, amplitude=0.35)
        levels: list[float] = []
        service, _recorder = make_service(ScriptedBackend(), pcm)
        service.start_listening(
            lambda _t: None,
            lambda _t: None,
            lambda _m: None,
            on_level=levels.append,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not levels:
            time.sleep(0.02)
        service.stop_listening()
        assert levels, "采集期间没有收到任何电平回调"
        assert max(levels) > 0.0
        assert all(0.0 <= value <= 1.0 for value in levels)


class TestRealtimeSessionForwardsLevel:
    def test_level_reaches_the_callbacks(self):
        """实时语音会话要把电平转发给界面。"""
        received: list[float] = []
        done = threading.Event()

        class _Voice:
            def start_listening(self, on_partial, on_final, on_error, **kwargs):
                level_cb = kwargs.get("on_level")
                assert level_cb is not None, "会话没有把 on_level 传给语音服务"
                for value in (0.1, 0.5, 0.9):
                    level_cb(value)
                done.set()
                return "listen-1"

            def stop_listening(self) -> None:
                pass

        class _Chat:
            def send_message(self, *args, **kwargs):
                return "gen-1"

            def cancel_generation(self, generation_id: str) -> None:
                pass

        callbacks = RealtimeCallbacks(on_level=received.append)
        session = RealtimeVoiceSession(
            _Voice(), _Chat(), "char-1", callbacks=callbacks
        )
        assert session.start() is True
        assert done.wait(timeout=5.0)
        assert received == [0.1, 0.5, 0.9]
