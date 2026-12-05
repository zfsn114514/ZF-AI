"""采集与 VAD 测试（纯 Python，无麦克风依赖）。"""

from __future__ import annotations

import pytest

from tests.voice.support import frame_size_for

from nexus_ai.services.voice.audio_utils import SAMPLE_RATE, silence, sine
from nexus_ai.services.voice.recorder import (
    EnergyVAD,
    MicrophoneRecorder,
    RecorderConfig,
    RecorderUnavailableError,
    RingBuffer,
    UtteranceSegmenter,
)


class TestEnergyVAD:
    def test_loud_frames_are_speech(self):
        vad = EnergyVAD(threshold=0.015, silence_frames=5)
        loud = sine(440, 0.03)
        assert all(vad.feed(loud) == "speech" for _ in range(10))

    def test_quiet_frames_eventually_end(self):
        vad = EnergyVAD(threshold=0.015, silence_frames=5)
        quiet = silence(0.03)
        results = [vad.feed(quiet) for _ in range(10)]
        assert results[:4] == ["silence"] * 4
        assert results[4] == "end"
        assert results[5] == "silence"  # end 只报一次

    def test_speech_resets_silence_counter(self):
        vad = EnergyVAD(threshold=0.015, silence_frames=3)
        quiet = silence(0.03)
        loud = sine(440, 0.03)
        assert vad.feed(quiet) == "silence"
        assert vad.feed(quiet) == "silence"
        assert vad.feed(loud) == "speech"  # 计数清零
        assert vad.feed(quiet) == "silence"
        assert vad.feed(quiet) == "silence"
        assert vad.feed(quiet) == "end"


class TestUtteranceSegmenter:
    def test_full_utterance_lifecycle(self):
        config = RecorderConfig()
        segmenter = UtteranceSegmenter(config)
        frame_size = config.frame_size
        utterance = sine(440, 1.0) + silence(1.3)

        ended_at = None
        for index, start in enumerate(range(0, len(utterance) - frame_size + 1, frame_size)):
            frame = utterance[start : start + frame_size]
            if segmenter.feed(frame):
                ended_at = index
                break

        assert ended_at is not None, "1.3s 静音后应判定语句结束"
        pcm = segmenter.take()
        assert len(pcm) >= SAMPLE_RATE  # 至少包含 1s 有声段
        assert not segmenter.speaking
        assert segmenter.take() == []  # 复位后为空

    def test_pure_silence_never_produces_segment(self):
        segmenter = UtteranceSegmenter()
        quiet = silence(0.03)
        for _ in range(200):
            assert not segmenter.feed(quiet)
        assert not segmenter.speaking

    def test_max_utterance_force_split(self):
        config = RecorderConfig(max_utterance_s=0.3)
        segmenter = UtteranceSegmenter(config)
        loud = sine(440, 0.03)
        frames = [loud] * 20
        assert any(segmenter.feed(f) for f in frames), "超长语句应被强制切分"

    def test_partial_snapshot_during_speech(self):
        segmenter = UtteranceSegmenter()
        loud = sine(440, 0.03)
        for _ in range(10):
            segmenter.feed(loud)
        snapshot = segmenter.snapshot()
        assert len(snapshot) == 10 * len(loud)
        assert segmenter.speaking


class TestRingBuffer:
    def test_capacity_and_snapshot(self):
        buffer = RingBuffer(100)
        buffer.extend(list(range(150)))
        assert len(buffer) == 100
        assert buffer.snapshot()[0] == 50
        buffer.clear()
        assert len(buffer) == 0

    def test_invalid_capacity(self):
        with pytest.raises(ValueError):
            RingBuffer(0)


class TestMicrophoneRecorder:
    def test_start_is_idempotent_and_stop_closes_once(self):
        opened, closed = [], []

        def factory(config, callback):
            class FakeStream:
                def start(self):
                    opened.append(1)

                def stop(self):
                    pass

                def close(self):
                    closed.append(1)

            return FakeStream()

        recorder = MicrophoneRecorder(stream_factory=factory)
        recorder.start(lambda frame: None)
        recorder.start(lambda frame: None)  # 幂等
        assert len(opened) == 1
        recorder.stop()
        assert len(closed) == 1
        recorder.stop()  # 再次 stop 安全
        assert len(closed) == 1

    def test_missing_sounddevice_degrades_gracefully(self):
        """默认工厂在无 sounddevice / 无设备时抛出带指引的不可用错误。"""
        recorder = MicrophoneRecorder()
        try:
            recorder.start(lambda frame: None)
        except RecorderUnavailableError as exc:
            assert str(exc)
            recorder.stop()
        else:
            # 环境里真的有麦克风：结束即可，不失败
            recorder.stop()

    def test_frame_size_matches_config(self):
        assert RecorderConfig().frame_size == frame_size_for(30)
        assert frame_size_for(30) == 480


if __name__ == "__main__":
    pytest.main([__file__])
