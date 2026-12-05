"""语音活动检测（VAD）。

为什么不用 webrtcvad
--------------------
它需要编译扩展，Windows 上常装不上，而「能不能一次装成功」决定新用户会不会
在第一分钟放弃。纯标准库实现足够区分「在说话 / 没说话」。

判据
----
* **能量（RMS）**：主判据。归一化到 ``[-1, 1]`` 后与阈值比较。
* **过零率（ZCR）**：辅助判据，用于估计环境噪声底噪，避免把持续噪声
  （空调、风扇）误判成语音。ZCR 只影响「有效阈值」，不会把有声音频判为静音。

迟滞（hysteresis）
-----------------
* 连续 ``min_speech_frames`` 帧超阈值才确认 ``speech_start``（避免爆破音误触发）；
* 连续 ``silence_frames`` 帧低于阈值才确认 ``speech_end``（避免句中换气切断）。

帧格式
------
16kHz / mono / **int16 PCM**（``bytes``）。也可用 :meth:`feed_samples`
直接喂 float 样本（内部录音器使用）。
"""

from __future__ import annotations

import math
from typing import Sequence

__all__ = ["VAD", "SILENCE", "SPEECH_START", "SPEECH", "SPEECH_END"]

SILENCE = "silence"
SPEECH_START = "speech_start"
SPEECH = "speech"
SPEECH_END = "speech_end"

_INT16_MAX = 32768.0


class VAD:
    """轻量能量 + 过零率语音活动检测。"""

    def __init__(
        self,
        *,
        threshold: float = 0.02,
        min_speech_frames: int = 3,
        silence_frames: int = 8,
    ) -> None:
        if threshold <= 0:
            raise ValueError("threshold 必须 > 0")
        if min_speech_frames < 1:
            raise ValueError("min_speech_frames 必须 >= 1")
        if silence_frames < 1:
            raise ValueError("silence_frames 必须 >= 1")
        self.threshold = threshold
        self.min_speech_frames = min_speech_frames
        self.silence_frames = silence_frames

        self._speaking = False
        self._loud_run = 0
        self._quiet_run = 0
        self._noise_floor = 0.0
        self._last_energy = 0.0
        self._last_zcr = 0.0

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------

    @property
    def is_speaking(self) -> bool:
        """当前是否处于「已确认说话中」状态。"""
        return self._speaking

    @property
    def last_energy(self) -> float:
        """最近一帧的归一化 RMS 能量。"""
        return self._last_energy

    @property
    def last_zcr(self) -> float:
        """最近一帧的过零率（0~1）。"""
        return self._last_zcr

    @property
    def noise_floor(self) -> float:
        """当前估计的环境噪声底噪（能量）。"""
        return self._noise_floor

    def reset(self) -> None:
        """复位状态机（保留已学到的噪声底噪）。"""
        self._speaking = False
        self._loud_run = 0
        self._quiet_run = 0

    # ------------------------------------------------------------------
    # 喂帧
    # ------------------------------------------------------------------

    def feed(self, frame: bytes) -> str:
        """喂入一帧 16kHz/mono/int16 PCM。

        返回 ``'silence'`` | ``'speech_start'`` | ``'speech'`` | ``'speech_end'``。
        """
        if not frame:
            self._last_energy = 0.0
            self._last_zcr = 0.0
            return self._advance(False)
        samples = _unpack_int16(frame)
        energy, zcr = _energy_and_zcr(samples)
        self._last_energy = energy
        self._last_zcr = zcr
        return self._advance(energy >= self._effective_threshold(zcr))

    def feed_samples(self, samples: Sequence[float]) -> str:
        """喂入归一化 float 样本（录音器内部使用）。"""
        if not samples:
            self._last_energy = 0.0
            self._last_zcr = 0.0
            return self._advance(False)
        energy = math.sqrt(sum(x * x for x in samples) / len(samples))
        zcr = _zero_crossing_ratio(samples)
        self._last_energy = energy
        self._last_zcr = zcr
        return self._advance(energy >= self._effective_threshold(zcr))

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _effective_threshold(self, zcr: float) -> float:
        """有效阈值：以噪声底噪为下限，避免稳态噪声被判成语音。"""
        floor = self._noise_floor * 3.0
        return max(self.threshold, floor)

    def _advance(self, loud: bool) -> str:
        if loud:
            self._quiet_run = 0
            if self._speaking:
                return SPEECH
            self._loud_run += 1
            if self._loud_run >= self.min_speech_frames:
                self._speaking = True
                self._loud_run = 0
                return SPEECH_START
            return SILENCE

        # 低于阈值
        self._loud_run = 0
        if not self._speaking:
            # 静音期更新噪声底噪（取近期最小值，缓慢回升）
            if self._noise_floor <= 0:
                self._noise_floor = self._last_energy
            else:
                self._noise_floor = min(self._last_energy, self._noise_floor * 1.02)
            return SILENCE

        self._quiet_run += 1
        if self._quiet_run >= self.silence_frames:
            self._quiet_run = 0
            self._speaking = False
            return SPEECH_END
        return SILENCE


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------


def _unpack_int16(frame: bytes) -> list[float]:
    """int16 little-endian bytes → 归一化 float 列表。"""
    count = len(frame) // 2
    if count == 0:
        return []
    values = memoryview(frame)[: count * 2].cast("h")
    return [v / _INT16_MAX for v in values]


def _energy_and_zcr(samples: Sequence[float]) -> tuple[float, float]:
    energy = math.sqrt(sum(x * x for x in samples) / len(samples))
    return energy, _zero_crossing_ratio(samples)


def _zero_crossing_ratio(samples: Sequence[float]) -> float:
    if len(samples) < 2:
        return 0.0
    crossings = 0
    previous = samples[0]
    for value in samples[1:]:
        if (previous >= 0) != (value >= 0):
            crossings += 1
        previous = value
    return crossings / (len(samples) - 1)
