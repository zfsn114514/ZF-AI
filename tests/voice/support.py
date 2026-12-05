"""语音测试公共配置：src 路径 + 合成音频 / 测试替身夹具。

CI 环境没有麦克风、没有 faster-whisper / vosk，全部用确定性替身与合成
PCM 驱动真实流水线；真实引擎的联调放在 test_real_asr.py（缺依赖时 skip）。
"""

from __future__ import annotations

import array
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Sequence

SRC = str(Path(__file__).resolve().parents[2] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import pytest  # noqa: E402

from nexus_ai.services.voice.audio_utils import (  # noqa: E402
    SAMPLE_RATE,
    concat,
    frame_iter,
    frame_size_for,
    sine,
    silence,
)
from nexus_ai.services.voice.recorder import RecorderConfig  # noqa: E402
from nexus_ai.services.voice.service import VoiceServiceImpl  # noqa: E402

SCRIPTED_TEXT = "今天天气不错，我们聊聊天吧。"


# ---------------------------------------------------------------------------
# 测试替身
# ---------------------------------------------------------------------------


class ScriptedBackend:
    """确定性识别替身：按音频时长线性给出增量 partial 与固定 final。"""

    name = "scripted"

    def __init__(
        self,
        final_text: str = SCRIPTED_TEXT,
        *,
        chars_per_second: float = 10.0,
        min_segment_samples: int = 8000,
        transcribe_delay_s: float = 0.0,
    ) -> None:
        self.final_text = final_text
        self.chars_per_second = chars_per_second
        self.min_segment_samples = min_segment_samples
        self.transcribe_delay_s = transcribe_delay_s
        self.segment_calls: list[int] = []
        self.partial_calls: list[int] = []
        self._lock = threading.Lock()

    def is_available(self) -> tuple[bool, str]:
        return (True, "")

    def transcribe_segment(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        with self._lock:
            self.segment_calls.append(len(pcm))
        if self.transcribe_delay_s:
            time.sleep(self.transcribe_delay_s)
        if len(pcm) < self.min_segment_samples:
            return ""
        return self.final_text

    def partial(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        with self._lock:
            self.partial_calls.append(len(pcm))
        seconds = len(pcm) / sample_rate
        chars = min(len(self.final_text), max(0, int(seconds * self.chars_per_second)))
        return self.final_text[:chars]


class UnavailableBackend:
    """模拟「模型/依赖缺失」的后端：绝不抛异常，只给指引。"""

    name = "unavailable"

    def __init__(self, reason: str = "ASR 后端不可用。请执行: pip install faster-whisper") -> None:
        self.reason = reason

    def is_available(self) -> tuple[bool, str]:
        return (False, self.reason)

    def transcribe_segment(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        return ""

    def partial(self, pcm: Sequence[float], sample_rate: int = 16000) -> str:
        return ""


class SyntheticRecorder:
    """把预置 PCM 按节奏推给流水线，实现 ``RecorderLike``。

    ``frame_delay_s=0`` 表示尽快灌入（CI 提速）；>0 时模拟实时节奏。
    """

    def __init__(
        self,
        pcm: Sequence[float],
        config: RecorderConfig | None = None,
        *,
        frame_delay_s: float = 0.0,
    ) -> None:
        self.config = config or RecorderConfig()
        self.pcm = list(pcm)
        self.frame_delay_s = frame_delay_s
        self.started = threading.Event()
        self.stopped = threading.Event()
        self._stop_requested = threading.Event()
        self._thread: threading.Thread | None = None
        self._frame_count = 0

    def start(self, on_frame: Callable[[Sequence[float]], None], on_error=None) -> None:
        self.started.set()
        frame_size = self.config.frame_size

        def feed() -> None:
            for frame in frame_iter(self.pcm, frame_size):
                if self._stop_requested.is_set():
                    return
                on_frame(frame)
                self._frame_count += 1
                if self.frame_delay_s:
                    time.sleep(self.frame_delay_s)

        self._thread = threading.Thread(target=feed, daemon=True, name="synthetic-recorder")
        self._thread.start()

    def stop(self) -> None:
        self._stop_requested.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self.stopped.set()

    @property
    def frames_pushed(self) -> int:
        return self._frame_count


class CallbackCollector:
    """收集三条回调及其发起线程，用于断言线程契约与回调节奏。"""

    def __init__(self) -> None:
        self.partials: list[str] = []
        self.finals: list[str] = []
        self.errors: list[str] = []
        self.threads: set[int] = set()
        self.first_partial = threading.Event()
        self.final_event = threading.Event()
        self.error_event = threading.Event()
        self._lock = threading.Lock()

    def on_partial(self, text: str) -> None:
        with self._lock:
            self.partials.append(text)
            self.threads.add(threading.get_ident())
        self.first_partial.set()

    def on_final(self, text: str) -> None:
        with self._lock:
            self.finals.append(text)
            self.threads.add(threading.get_ident())
        self.final_event.set()

    def on_error(self, text: str) -> None:
        with self._lock:
            self.errors.append(text)
            self.threads.add(threading.get_ident())
        self.error_event.set()


class FakeTTSBackend:
    """确定性的 TTS 替身：按句产出假 WAV 字节，可模拟慢速与故障。"""

    name = "fake-tts"

    def __init__(self, *, delay_s: float = 0.0, available: bool = True, reason: str = "") -> None:
        self.delay_s = delay_s
        self.available = available
        self.reason = reason
        self.calls: list[str] = []
        self.options: list = []
        self._lock = threading.Lock()

    def is_available(self) -> tuple[bool, str]:
        return (self.available, self.reason)

    def synthesize(self, text: str, options=None):
        with self._lock:
            self.calls.append(text)
            self.options.append(options)
        if self.delay_s:
            time.sleep(self.delay_s)
        yield b"RIFF-fake-wav:" + text.encode("utf-8")

    def list_voices(self):
        return ["Fake Voice A", "Fake Voice B"]


class FakePlayer:
    """确定性的播放替身：记录播放内容与打断次数。"""

    name = "fake-player"

    def __init__(self, *, available: bool = True, reason: str = "") -> None:
        self.available = available
        self.reason = reason
        self.played: list[bytes] = []
        self.stopped = 0
        self._lock = threading.Lock()

    def is_available(self) -> tuple[bool, str]:
        return (self.available, self.reason)

    def play(self, audio: bytes) -> None:
        with self._lock:
            self.played.append(audio)

    def stop(self) -> None:
        with self._lock:
            self.stopped += 1


# ---------------------------------------------------------------------------
# 合成音频
# ---------------------------------------------------------------------------


def make_utterance(
    *,
    speech_s: float = 1.0,
    silence_s: float = 1.3,
    freq: float = 440.0,
    amplitude: float = 0.5,
) -> "object":
    """一句话音频：有声段 + 足够长的静音段（触发 1.2s 静音判段）。"""
    return concat(
        sine(freq, speech_s, SAMPLE_RATE, amplitude),
        silence(silence_s, SAMPLE_RATE),
    )


def make_long_speech(duration_s: float = 10.0) -> "object":
    return sine(300.0, duration_s, SAMPLE_RATE, 0.5)


#: 真实联调用的一句话（系统 TTS 念出来，再喂给真实识别引擎）
REAL_SPEECH_TEXT = "今晚的星空，像是宇宙深处的秘密。"


def make_real_speech_pcm(text: str = REAL_SPEECH_TEXT) -> tuple:
    """用系统 TTS 合成**真正的语音**，重采样到 16k 并补一段静音。

    真实识别引擎对正弦音（tone）会正确地返回空串——所以联调必须喂
    真语音，否则测的是"引擎是否会对噪声产生幻觉"。

    Returns:
        ``(pcm, sample_rate)``；TTS 不可用时抛 ``RuntimeError``。
    """
    import io
    import wave

    from nexus_ai.services.voice.audio_utils import resample
    from nexus_ai.services.voice.tts import create_default_tts

    backend = create_default_tts()
    if backend is None:
        raise RuntimeError("系统 TTS 不可用，无法生成联调语音")
    audio = b"".join(backend.synthesize(text))
    if not audio:
        raise RuntimeError("TTS 未产出音频")
    with wave.open(io.BytesIO(audio), "rb") as handle:
        rate = handle.getframerate()
        channels = handle.getnchannels()
        raw = handle.readframes(handle.getnframes())
    import struct

    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    if channels > 1:
        samples = samples[::channels]
    pcm = array.array("f", (s / 32768.0 for s in samples))
    pcm = resample(pcm, rate, SAMPLE_RATE)
    # 结尾补静音，触发"1.2s 静音判段"
    pcm = concat(pcm, silence(1.4, SAMPLE_RATE))
    return pcm, SAMPLE_RATE


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture
def recorder_config() -> RecorderConfig:
    return RecorderConfig()


@pytest.fixture
def backend() -> ScriptedBackend:
    return ScriptedBackend()


@pytest.fixture
def callbacks() -> CallbackCollector:
    return CallbackCollector()


def make_service(
    backend,
    pcm: Sequence[float],
    *,
    partial_interval_s: float = 0.05,
    frame_delay_s: float = 0.0,
    recorder_config: RecorderConfig | None = None,
    tts_backend=None,
    player=None,
    max_session_s: float = 60.0,
    silence_end_s: float = 1.2,
) -> tuple[VoiceServiceImpl, SyntheticRecorder]:
    """构造带合成采集器的真实 VoiceServiceImpl。"""
    holder: dict[str, SyntheticRecorder] = {}

    def factory() -> SyntheticRecorder:
        recorder = SyntheticRecorder(
            pcm, recorder_config or RecorderConfig(), frame_delay_s=frame_delay_s
        )
        holder["recorder"] = recorder
        return recorder

    service = VoiceServiceImpl(
        backend,
        recorder_factory=factory,
        recorder_config=recorder_config or RecorderConfig(),
        partial_interval_s=partial_interval_s,
        tts_backend=tts_backend,
        player=player,
        max_session_s=max_session_s,
        silence_end_s=silence_end_s,
    )
    return service, holder.get("recorder")  # type: ignore[return-value]


def wait_for(event: threading.Event, timeout: float = 8.0) -> bool:
    return event.wait(timeout)


__all__ = [
    "SCRIPTED_TEXT",
    "ScriptedBackend",
    "UnavailableBackend",
    "SyntheticRecorder",
    "CallbackCollector",
    "FakeTTSBackend",
    "FakePlayer",
    "make_utterance",
    "make_long_speech",
    "make_real_speech_pcm",
    "REAL_SPEECH_TEXT",
    "make_service",
    "wait_for",
    "frame_size_for",
    "SAMPLE_RATE",
]
