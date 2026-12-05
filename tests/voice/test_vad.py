"""VAD（能量 + 过零率）行为测试。

同时覆盖交付验收脚本中的标准场景（100ms 帧）。
"""

from __future__ import annotations

import struct

import pytest

from nexus_ai.services.voice.vad import SILENCE, SPEECH, SPEECH_END, SPEECH_START, VAD


def pcm(samples: int, value: int) -> bytes:
    return struct.pack(f"<{samples}h", *([value] * samples))


def alternating(samples: int, amplitude: int = 8000) -> bytes:
    """带过零率的「类语音」信号。"""
    data = [amplitude if i % 2 == 0 else -amplitude for i in range(samples)]
    return struct.pack(f"<{samples}h", *data)


class TestVAD:
    def test_acceptance_script(self):
        """交付验收脚本的标准场景。"""
        vad = VAD()
        silence = pcm(1600, 0)
        loud = pcm(1600, 8000)

        assert [vad.feed(silence) for _ in range(10)] == [SILENCE] * 10
        loud_results = [vad.feed(loud) for _ in range(5)]
        assert SPEECH_START in loud_results
        assert SPEECH in loud_results
        assert loud_results.index(SPEECH_START) == 2  # 连续 3 帧才确认

        quiet_results = [vad.feed(silence) for _ in range(12)]
        assert SPEECH_END in quiet_results
        assert quiet_results.index(SPEECH_END) == 7  # 连续 8 帧才结束

    def test_single_loud_frame_does_not_trigger_speech(self):
        vad = VAD()
        assert vad.feed(pcm(1600, 8000)) == SILENCE
        assert vad.feed(pcm(1600, 0)) == SILENCE
        assert not vad.is_speaking

    def test_speech_state_transitions(self):
        vad = VAD()
        for _ in range(3):
            vad.feed(pcm(1600, 8000))
        assert vad.is_speaking
        for _ in range(8):
            vad.feed(pcm(1600, 0))
        assert not vad.is_speaking

    def test_reset_clears_state(self):
        vad = VAD()
        for _ in range(3):
            vad.feed(pcm(1600, 8000))
        assert vad.is_speaking
        vad.reset()
        assert not vad.is_speaking
        # 复位后需要重新确认
        assert vad.feed(pcm(1600, 8000)) == SILENCE

    def test_energy_and_zcr_are_exposed(self):
        vad = VAD()
        vad.feed(alternating(1600))
        assert vad.last_energy > 0.1
        assert vad.last_zcr > 0.9

        vad.feed(pcm(1600, 0))
        assert vad.last_energy == 0.0
        assert vad.last_zcr == 0.0

    def test_empty_frame_is_silence(self):
        vad = VAD()
        assert vad.feed(b"") == SILENCE

    def test_float_samples_path(self):
        vad = VAD()
        loud = [0.5, -0.5] * 800
        quiet = [0.0] * 1600
        for _ in range(3):
            vad.feed_samples(loud)
        assert vad.is_speaking
        for _ in range(8):
            vad.feed_samples(quiet)
        assert not vad.is_speaking

    def test_invalid_parameters(self):
        with pytest.raises(ValueError):
            VAD(threshold=0)
        with pytest.raises(ValueError):
            VAD(min_speech_frames=0)
        with pytest.raises(ValueError):
            VAD(silence_frames=0)


if __name__ == "__main__":
    pytest.main([__file__])
