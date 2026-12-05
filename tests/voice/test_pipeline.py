"""预置 WAV 驱动完整流水线：采集 → VAD 分段 → 识别 → final。

CI 无麦克风：用合成的中文短句 WAV 通过 ``SyntheticRecorder`` 灌入真实
``VoiceServiceImpl`` 流水线；识别后端用确定性 ``ScriptedBackend``。
真实引擎（faster-whisper / vosk）的联调见 ``test_real_asr.py``。
"""

from __future__ import annotations

import threading
import time

import pytest

from tests.voice.support import (
    SCRIPTED_TEXT,
    CallbackCollector,
    ScriptedBackend,
    make_service,
    make_utterance,
    wait_for,
)

from nexus_ai.services.voice.audio_utils import read_wav, silence, write_wav


class TestWavDrivenPipeline:
    def test_wav_file_produces_final_with_keyword(self, tmp_path):
        """预置 WAV（中文短句占位音）→ final 非空且包含关键词。"""
        # 生成预置 WAV；CI 中为合成音，真实环境可替换为真人录音的同名文件
        wav_path = write_wav(tmp_path / "zh_short_sentence.wav", make_utterance())
        pcm, rate = read_wav(wav_path)
        assert rate == 16000

        service, _recorder = make_service(ScriptedBackend(), pcm)
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert wait_for(callbacks.final_event, timeout=8.0)
        service.stop_listening()
        service.wait_idle()

        final = callbacks.finals[0]
        assert final, "final 文本非空"
        assert "天气" in final
        assert "聊天" in final
        assert callbacks.errors == []

    def test_two_utterances_stop_after_first_silence(self):
        """静音 1.2s 自动断句并**结束录音**：只提交第一句。"""
        pcm = (
            make_utterance(speech_s=0.6, silence_s=1.3)
            + make_utterance(speech_s=0.6, silence_s=1.3)
        )
        service, _recorder = make_service(ScriptedBackend(), pcm)
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        assert wait_for(callbacks.final_event, timeout=8.0)
        deadline_time = time.monotonic() + 5.0
        while len(callbacks.finals) < 2 and time.monotonic() < deadline_time:
            time.sleep(0.05)
        service.stop_listening()
        service.wait_idle()

        # 自动断句后录音已结束，只有一句被提交
        assert len(callbacks.finals) == 1
        assert callbacks.finals[0] == SCRIPTED_TEXT
        assert not service.listening, "静音自动断句后应自动结束录音"

    def test_silence_only_produces_no_final(self):
        """纯静音不应触发 final。"""
        service, _recorder = make_service(
            ScriptedBackend(), silence(3.0), partial_interval_s=0.05
        )
        callbacks = CallbackCollector()
        service.start_listening(
            callbacks.on_partial, callbacks.on_final, callbacks.on_error
        )
        got_final = callbacks.final_event.wait(1.5)
        service.stop_listening()
        service.wait_idle()
        assert not got_final
        assert callbacks.finals == []


if __name__ == "__main__":
    pytest.main([__file__])
