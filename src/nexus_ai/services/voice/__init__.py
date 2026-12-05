"""语音服务（ASR / TTS）。

- ``recorder``  : 麦克风采集 + 能量 VAD（Agent 06）
- ``vad``       : 能量 + 过零率语音活动检测（迟滞判定）
- ``asr``       : 识别后端抽象（Streaming Paraformer / faster-whisper / vosk 懒加载）
- ``tts``       : 语音合成后端（Windows SAPI / pyttsx3）
- ``player``    : 音频播放层（sounddevice / winsound / 无声占位）
- ``service``   : ``VoiceServiceImpl``，实现 UI 契约 ``VoiceService`` 协议

线程契约：所有 ``on_partial`` / ``on_final`` / ``on_error`` 回调都从后台线程
发起，绝不占用 GUI 线程；识别与播放也绝不在 GUI 线程执行。

零参工厂 :func:`create_voice_service` 供 ``nexus_ai.runtime.registry`` 探测。
"""

from .asr import (
    ASRBackend,
    ParaformerBackend,
    VoskBackend,
    WhisperBackend,
    asr_model_dir,
    create_default_backend,
    model_hint,
    probe_asr,
)
from .audio_utils import SAMPLE_RATE
from .player import (
    AudioPlayer,
    NullPlayer,
    SoundDevicePlayer,
    WinSoundPlayer,
    create_default_player,
)
from .realtime import (
    RealtimeCallbacks,
    RealtimeState,
    RealtimeVoiceSession,
    split_for_speech,
)
from .recorder import (
    EnergyVAD,
    MicrophoneRecorder,
    RecorderConfig,
    RecorderUnavailableError,
    RingBuffer,
    UtteranceSegmenter,
    probe_input_device,
)
from .service import VoiceServiceImpl
from .tts import (
    ModelTTSBackend,
    ModelTTSConfig,
    Pyttsx3Backend,
    SapiTTSBackend,
    TTSBackend,
    TTSUnavailableError,
    create_default_tts,
    create_tts_from_settings,
    split_sentences,
)
from .vad import VAD

__all__ = [
    "RealtimeCallbacks",
    "RealtimeState",
    "RealtimeVoiceSession",
    "split_for_speech",
    "ASRBackend",
    "ParaformerBackend",
    "VoskBackend",
    "WhisperBackend",
    "create_default_backend",
    "probe_asr",
    "model_hint",
    "asr_model_dir",
    "SAMPLE_RATE",
    "AudioPlayer",
    "NullPlayer",
    "SoundDevicePlayer",
    "WinSoundPlayer",
    "create_default_player",
    "EnergyVAD",
    "MicrophoneRecorder",
    "RecorderConfig",
    "RecorderUnavailableError",
    "RingBuffer",
    "UtteranceSegmenter",
    "probe_input_device",
    "VoiceServiceImpl",
    "Pyttsx3Backend",
    "SapiTTSBackend",
    "ModelTTSBackend",
    "ModelTTSConfig",
    "TTSBackend",
    "TTSUnavailableError",
    "create_default_tts",
    "create_tts_from_settings",
    "split_sentences",
    "VAD",
    "create_voice_service",
]


def create_voice_service() -> VoiceServiceImpl:
    """零参工厂，供 ``runtime.registry`` 与 bootstrap 探测。

    **永不抛异常**：缺少 sounddevice / ASR 模型 / TTS 引擎时仍返回可用实例，
    降级表现为 ``is_available() is False`` 与可操作的错误提示。
    """
    return VoiceServiceImpl()
