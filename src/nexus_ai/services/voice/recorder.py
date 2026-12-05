"""麦克风采集与简易 VAD。

设计要点：
* 采集：sounddevice ``InputStream``，16kHz / mono / float32，回调线程只做
  入队拷贝，识别与 VAD 都不在音频回调里执行。
* 依赖全部懒加载：未安装 sounddevice 或设备缺失/被占用时抛出
  ``RecorderUnavailableError``（携带可读原因），由上层转为 ``on_error``，
  绝不让异常直接冒到 UI。
* VAD/分段为纯 Python 确定性逻辑，可在无麦克风环境下用合成帧充分测试。
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable, Sequence

from .audio_utils import SAMPLE_RATE, frame_size_for, rms

FrameCallback = Callable[[Sequence[float]], None]
ErrorCallback = Callable[[str], None]

FRAME_MS = 30
SILENCE_TRIGGER_S = 1.2
#: 语音判定的**绝对下限**（RMS）。
#:
#: 真正的阈值是相对的（``VAD`` 用噪声底噪 × 3 动态抬高），这里只兜底——
#: 实测很多 USB 麦克风默认增益很低（安静房间峰值只有 0.005～0.01），
#: 用 0.015 当绝对下限会把**所有**语音判成静音，用户看到的就是
#: "麦克风没反应"。绝对下限压低、相对规则保持，安静麦也能正常触发。
SPEAK_FLOOR = 0.003


class RecorderUnavailableError(RuntimeError):
    """麦克风不可用（未安装 PortAudio / 设备缺失 / 被占用）。"""


@dataclass(slots=True)
class RecorderConfig:
    sample_rate: int = SAMPLE_RATE
    frame_ms: int = FRAME_MS
    """每帧时长（毫秒），默认 30ms ≈ 480 样本。"""

    silence_threshold: float = SPEAK_FLOOR
    """能量 RMS 阈值，低于它视为静音（自动增益之后）。"""

    silence_duration_s: float = SILENCE_TRIGGER_S
    """连续静音多久判定一句话结束。"""

    max_utterance_s: float = 15.0
    """超长语句强制切分，避免缓冲无限增长。"""

    ring_seconds: float = 30.0
    """环形缓冲保留时长（用于回溯与调试）。"""

    agc: bool = True
    """是否启用自动增益（见 :class:`AutoGain`）。

    实测很多 USB 麦克风的默认增益很低（房间安静时峰值只有 0.005～0.01），
    固定阈值 0.015 会把**所有**语音判成静音——用户看到的就是"麦克风没反应"。
    开了自动增益，安静麦也能正常触发。
    """

    agc_target: float = 0.3
    """自动增益的目标峰值（归一化幅度）。"""

    agc_max_gain: float = 20.0
    """自动增益的最大放大倍数（防止把底噪放大成语音）。"""

    @property
    def frame_size(self) -> int:
        return frame_size_for(self.frame_ms, self.sample_rate)


class AutoGain:
    """自动增益（AGC）：把安静麦克风的信号拉到可用电平。

    做法：维护一个**缓慢衰减**的峰值估计，增益 = 目标峰值 / 估计峰值，
    并限制在 ``[1, max_gain]``。安静的房间不会把底噪放大成语音
    （底噪的峰值本来就低，增益上限又压着），说话时峰值抬高、增益自动回落。

    放在采集回调里、VAD 与识别之前——这样**检测**和**识别**同时受益。
    """

    def __init__(
        self,
        *,
        target: float = 0.35,
        max_gain: float = 25.0,
        decay: float = 0.995,
        floor: float = 1e-4,
    ) -> None:
        self.target = target
        self.max_gain = max_gain
        self.decay = decay
        self.floor = floor
        self._peak = 0.0

    @property
    def gain(self) -> float:
        """当前增益倍率。"""
        if self._peak <= self.floor:
            return 1.0
        return max(1.0, min(self.max_gain, self.target / self._peak))

    def process(self, samples: Sequence[float]) -> list[float]:
        """处理一帧样本，返回增益后的新列表。"""
        if not samples:
            return []
        peak = max(abs(x) for x in samples)
        # 峰值缓慢衰减：短暂的大声不会立刻把增益压下去
        self._peak = peak if peak > self._peak * self.decay else self._peak * self.decay
        if peak <= self.floor:
            return list(samples)
        gain = self.gain
        if gain <= 1.001:
            return list(samples)
        clipped = 0.999
        return [max(-clipped, min(clipped, x * gain)) for x in samples]


class RingBuffer:
    """定容环形缓冲（线程安全），保存最近 N 个样本。"""

    def __init__(self, capacity: int) -> None:
        if capacity <= 0:
            raise ValueError("capacity 必须 > 0")
        self._capacity = capacity
        self._data = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def extend(self, samples: Sequence[float]) -> None:
        with self._lock:
            self._data.extend(samples)

    def snapshot(self) -> list[float]:
        with self._lock:
            return list(self._data)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


class EnergyVAD:
    """能量阈值 + 静音计时。纯函数式状态机，无音频依赖。"""

    def __init__(self, threshold: float = SPEAK_FLOOR, silence_frames: int = 40) -> None:
        """``silence_frames``：连续多少个静音帧判定语句结束（30ms 帧 × 40 ≈ 1.2s）。"""
        if silence_frames < 1:
            raise ValueError("silence_frames 必须 >= 1")
        self.threshold = threshold
        self.silence_frames = silence_frames
        self._quiet_run = 0

    def feed(self, frame: Sequence[float]) -> str:
        """喂入一帧，返回 ``"speech"`` | ``"silence"`` | ``"end"``。

        ``"end"`` 只在刚刚累计满静音时长时返回一次。
        """
        level = rms(frame)
        if level >= self.threshold:
            self._quiet_run = 0
            return "speech"
        self._quiet_run += 1
        if self._quiet_run >= self.silence_frames:
            self._quiet_run = 0
            return "end"
        return "silence"

    def reset(self) -> None:
        self._quiet_run = 0


class UtteranceSegmenter:
    """把帧流组装成语句段：语音开始累积，静音满 1.2s 或超长时结束。"""

    def __init__(self, config: RecorderConfig | None = None) -> None:
        config = config or RecorderConfig()
        self.config = config
        self.vad = EnergyVAD(
            threshold=config.silence_threshold,
            silence_frames=max(
                1, round(config.silence_duration_s * 1000 / config.frame_ms)
            ),
        )
        self._max_frames = max(1, round(config.max_utterance_s * 1000 / config.frame_ms))
        self._current: list[float] = []
        self._frame_count = 0

    @property
    def speaking(self) -> bool:
        return bool(self._current)

    def feed(self, frame: Sequence[float]) -> bool:
        """喂入一帧。返回 True 表示「语句刚刚结束」，可调用 :meth:`take`。"""
        verdict = self.vad.feed(frame)
        if verdict == "speech":
            self._current.extend(frame)
            self._frame_count += 1
            return self._frame_count >= self._max_frames
        if verdict == "silence":
            if self.speaking:
                # 结尾静音一并保留，让后端能看到完整的尾音
                self._current.extend(frame)
                self._frame_count += 1
            return False
        # verdict == "end"：静音计时满
        return self.speaking

    def snapshot(self) -> list[float]:
        """当前累积（未结束）语句的样本副本，供增量 partial 识别。"""
        return list(self._current)

    def take(self) -> list[float]:
        """取走已结束的语句样本并复位状态。"""
        data = self._current
        self._current = []
        self._frame_count = 0
        self.vad.reset()
        return data


class MicrophoneRecorder:
    """sounddevice 采集器。``stream_factory`` 可注入以便测试替换。

    工厂签名：``(config, audio_callback) -> stream``，stream 需具备
    ``start()`` / ``stop()`` / ``close()``。
    """

    def __init__(
        self,
        config: RecorderConfig | None = None,
        *,
        stream_factory: Callable[[RecorderConfig, FrameCallback], object] | None = None,
    ) -> None:
        self.config = config or RecorderConfig()
        self._stream_factory = stream_factory or _sounddevice_stream_factory
        self._stream: object | None = None
        self._on_frame: FrameCallback | None = None
        self._on_error: ErrorCallback | None = None
        self._lock = threading.Lock()
        self._agc = AutoGain(
            target=self.config.agc_target, max_gain=self.config.agc_max_gain
        )

    def start(self, on_frame: FrameCallback, on_error: ErrorCallback | None = None) -> None:
        """打开输入流。失败抛 ``RecorderUnavailableError``。"""
        with self._lock:
            if self._stream is not None:
                return
            self._on_frame = on_frame
            self._on_error = on_error
            try:
                self._stream = self._stream_factory(self.config, self._audio_callback)
                self._stream.start()
            except RecorderUnavailableError:
                self._stream = None
                raise
            except Exception as exc:  # PortAudio 设备占用/缺失等
                self._stream = None
                raise RecorderUnavailableError(f"麦克风打开失败: {exc}") from exc

    def stop(self) -> None:
        """立即停止采集；音频回调随后不再投递帧。"""
        with self._lock:
            stream = self._stream
            self._stream = None
            self._on_frame = None
        if stream is None:
            return
        try:
            stream.stop()
            stream.close()
        except Exception:  # 设备可能已被系统移除
            pass

    @property
    def running(self) -> bool:
        with self._lock:
            return self._stream is not None

    # 供 sounddevice 回调使用 ------------------------------------------------

    def _audio_callback(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        if status:
            handler = self._on_error
            if handler is not None:
                handler(f"音频输入异常: {status}")
        callback = self._on_frame
        if callback is not None:
            # 必须拷贝：PortAudio 复用缓冲区
            samples = list(indata[:, 0])
            if self.config.agc:
                samples = self._agc.process(samples)
            callback(samples)


def probe_input_device() -> tuple[bool, str]:
    """不打开流的轻量探测：sounddevice 是否可用、是否有输入设备。"""
    try:
        import sounddevice as sd  # noqa: PLC0415
    except Exception as exc:
        return (
            False,
            "未安装 sounddevice / PortAudio，无法采集麦克风。"
            "请执行: pip install sounddevice （Windows 需同时安装 PortAudio 运行库）",
        )
    try:
        devices = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
    except Exception as exc:
        return (False, f"枚举音频设备失败: {exc}")
    if not devices:
        return (False, "未检测到任何输入设备（麦克风）")
    return (True, "")


def _sounddevice_stream_factory(
    config: RecorderConfig, audio_callback: Callable[[object, int, object, object], None]
) -> object:
    """默认工厂：懒加载 sounddevice，缺失时给出安装指引。"""
    try:
        import sounddevice as sd  # noqa: PLC0415
    except Exception as exc:  # ImportError 或 PortAudio 库缺失
        raise RecorderUnavailableError(
            "未安装 sounddevice / PortAudio，无法采集麦克风。"
            "请执行: pip install sounddevice （Windows 需同时安装 PortAudio 运行库）"
        ) from exc
    try:
        devices = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
    except Exception as exc:
        raise RecorderUnavailableError(f"枚举音频设备失败: {exc}") from exc
    if not devices:
        raise RecorderUnavailableError("未检测到任何输入设备（麦克风）")
    return sd.InputStream(
        samplerate=config.sample_rate,
        channels=1,
        dtype="float32",
        blocksize=config.frame_size,
        callback=audio_callback,
    )


__all__ = [
    "RecorderConfig",
    "AutoGain",
    "RecorderUnavailableError",
    "RingBuffer",
    "EnergyVAD",
    "UtteranceSegmenter",
    "MicrophoneRecorder",
    "probe_input_device",
    "FRAME_MS",
    "SILENCE_TRIGGER_S",
]
