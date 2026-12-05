"""识别后端抽象测试：可用性报告、懒加载降级、WAV 工具。"""

from __future__ import annotations

import pytest

from tests.voice.support import ScriptedBackend

from nexus_ai.services.voice.asr import (
    VoskBackend,
    WhisperBackend,
    create_default_backend,
)
from nexus_ai.services.voice.audio_utils import (
    SAMPLE_RATE,
    read_wav,
    sine,
    to_int16_bytes,
    write_wav,
)


class TestBackendAvailability:
    def test_whisper_backend_reports_missing_dependency_with_hint(self):
        backend = WhisperBackend()
        ok, reason = backend.is_available()
        if ok:
            pytest.skip("环境中已安装 faster-whisper，降级路径不适用")
        assert not ok
        assert "faster-whisper" in reason
        assert "pip install" in reason

    def test_whisper_missing_backend_never_raises_on_transcribe(self):
        backend = WhisperBackend()
        ok, _ = backend.is_available()
        if ok:
            pytest.skip("环境中已安装 faster-whisper")
        # 未安装时识别必须安静地返回空串，绝不抛异常
        assert backend.transcribe_segment(sine(440, 0.5)) == ""

    def test_vosk_backend_reports_model_hint(self):
        backend = VoskBackend()
        ok, reason = backend.is_available()
        if ok:
            pytest.skip("环境中已配置可用 Vosk 模型")
        assert not ok
        assert "vosk" in reason.lower()

    def test_default_backend_is_none_or_usable(self):
        backend = create_default_backend()
        if backend is None:
            assert True  # CI 期望路径：全部不可用
        else:
            ok, _ = backend.is_available()
            assert ok

    def test_scripted_backend_is_deterministic(self):
        backend = ScriptedBackend(final_text="你好世界")
        assert backend.is_available() == (True, "")
        pcm = sine(440, 2.0)
        assert backend.transcribe_segment(pcm) == "你好世界"
        assert backend.transcribe_segment(sine(440, 0.1)) == ""  # 太短不识别
        assert backend.partial(pcm) == "你好世界"
        first = backend.partial(sine(440, 0.5))
        second = backend.partial(sine(440, 0.5))
        assert first == second


class TestWavUtils:
    def test_wav_roundtrip(self, tmp_path):
        pcm = sine(440, 0.5)
        path = write_wav(tmp_path / "utterance.wav", pcm)
        loaded, rate = read_wav(path)
        assert rate == SAMPLE_RATE
        assert len(loaded) == len(pcm)
        assert abs(loaded[100] - pcm[100]) < 1e-3

    def test_int16_bytes_conversion(self):
        data = to_int16_bytes([0.0, 0.5, -0.5, 1.0])
        assert len(data) == 8
        import struct

        values = struct.unpack("<4h", data)
        assert values == (0, 16383, -16383, 32767)


if __name__ == "__main__":
    pytest.main([__file__])
