"""真实 ASR 引擎联调（可选）。

环境装有 faster-whisper 或 vosk 且模型就绪时跑真实识别；
否则 skip 并打印下载指引——保证 CI 无依赖时全绿。
"""

from __future__ import annotations

import pytest

from tests.voice.support import (
    CallbackCollector,
    REAL_SPEECH_TEXT,
    make_real_speech_pcm,
    make_service,
    wait_for,
)

from nexus_ai.services.voice.asr import ParaformerBackend, VoskBackend, WhisperBackend
from nexus_ai.services.voice.audio_utils import read_wav, write_wav


def _pick_real_backend():
    for backend in (ParaformerBackend(), VoskBackend(), WhisperBackend()):
        ok, _reason = backend.is_available()
        if ok:
            return backend
    return None


REAL_BACKEND = _pick_real_backend()

pytestmark = pytest.mark.skipif(
    REAL_BACKEND is None,
    reason=(
        "无可用真实 ASR 引擎。安装指引：pip install faster-whisper"
        "（首次运行自动下载 small 模型）；或 pip install vosk 并从"
        " https://alphacephei.com/vosk/models 下载中文模型。"
    ),
)


def test_real_engine_recognizes_synthesized_tone(tmp_path):
    """真实引擎在**真语音**上必须给出非空 final（不校验具体词）。

    注意：喂正弦音是不行的——真实引擎对非语音正确地返回空串，
    那样测出来的只是"引擎会不会对噪声产生幻觉"。
    这里用系统 TTS 念一句中文，再喂给真实引擎。
    """
    try:
        pcm, _rate = make_real_speech_pcm()
    except RuntimeError as exc:  # 没有系统 TTS 就跳过
        pytest.skip(f"系统 TTS 不可用：{exc}")

    service, _recorder = make_service(REAL_BACKEND, pcm)
    callbacks = CallbackCollector()
    service.start_listening(
        callbacks.on_partial, callbacks.on_final, callbacks.on_error
    )
    got_final = callbacks.final_event.wait(60.0)
    service.stop_listening()
    service.wait_idle()
    assert got_final, "真实引擎 60s 内未产出 final"
    assert callbacks.finals, "final 应非空"
    assert callbacks.finals[0].strip(), "final 不应只有空白"
    print(f"[真实 ASR] {REAL_BACKEND.name} 识别结果：{callbacks.finals[0]!r}（原文 {REAL_SPEECH_TEXT!r}）")
