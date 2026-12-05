"""音频播放层。

播放与合成解耦：TTS 后端只负责产出音频字节，播放器负责放出来。
这样在没有声卡的机器上也能跑通逻辑（``NullPlayer``），
而合成后端仍可单独替换。

实现优先级：
1. ``SoundDevicePlayer`` —— sounddevice（可指定设备/采样率，音质好）；
2. ``WinSoundPlayer``   —— Python 标准库 ``winsound``（Windows 自带，零依赖）；
3. ``NullPlayer``       —— 无声占位（无音频设备时仍保持逻辑闭环）。
"""

from __future__ import annotations

import shutil
import wave
from typing import Protocol, runtime_checkable

__all__ = [
    "AudioPlayer",
    "SoundDevicePlayer",
    "WinSoundPlayer",
    "NullPlayer",
    "create_default_player",
]


@runtime_checkable
class AudioPlayer(Protocol):
    """播放器最小契约。"""

    name: str

    def is_available(self) -> tuple[bool, str]:
        """返回 ``(是否可用, 原因)``。"""
        ...

    def play(self, audio: bytes) -> None:
        """播放一段音频字节（阻塞直到播完或被打断）。"""
        ...

    def stop(self) -> None:
        """打断当前播放。"""
        ...


class NullPlayer:
    """无声播放器：不产出声音，但保持播放时序（用于无音频设备/测试）。"""

    name = "null"

    def is_available(self) -> tuple[bool, str]:
        return (False, "没有可用的音频输出设备")

    def play(self, audio: bytes) -> None:
        raise RuntimeError("没有可用的音频输出设备")

    def stop(self) -> None:
        return None


class WinSoundPlayer:
    """Windows 自带 ``winsound`` 播放（零第三方依赖）。"""

    name = "winsound"

    def __init__(self) -> None:
        self._available = shutil.which("powershell") is not None
        try:  # pragma: no cover - 仅 Windows
            import winsound  # noqa: F401, PLC0415

            self._winsound = winsound
        except Exception:
            self._winsound = None
            self._available = False

    def is_available(self) -> tuple[bool, str]:
        if self._winsound is None:
            return (False, "当前平台不支持 winsound 播放（仅 Windows 可用）")
        return (True, "")

    def play(self, audio: bytes) -> None:
        if self._winsound is None or not audio:
            raise RuntimeError("没有可播放的音频或输出设备")
        self._winsound.PlaySound(audio, self._winsound.SND_MEMORY)

    def stop(self) -> None:
        if self._winsound is None:
            return
        try:
            self._winsound.PlaySound(None, self._winsound.SND_PURGE)
        except Exception:
            pass


class SoundDevicePlayer:
    """sounddevice 播放（需要安装 sounddevice）。"""

    name = "sounddevice"

    def __init__(self) -> None:
        self._sd = None
        try:  # pragma: no cover - 依赖可选
            import sounddevice as sd  # noqa: PLC0415

            self._sd = sd
        except Exception:
            self._sd = None

    def is_available(self) -> tuple[bool, str]:
        if self._sd is None:
            return (False, "未安装 sounddevice，无法播放音频。请执行: pip install sounddevice")
        try:
            outputs = [
                d for d in self._sd.query_devices() if d.get("max_output_channels", 0) > 0
            ]
        except Exception as exc:
            return (False, f"枚举音频输出设备失败: {exc}")
        if not outputs:
            return (False, "未检测到音频输出设备")
        return (True, "")

    def play(self, audio: bytes) -> None:
        if self._sd is None or not audio:
            raise RuntimeError("没有可播放的音频或输出设备")
        import io
        import numpy as np

        with wave.open(io.BytesIO(audio), "rb") as handle:
            frames = handle.readframes(handle.getnframes())
            rate = handle.getframerate()
            channels = handle.getnchannels()
            width = handle.getsampwidth()
        if not frames or width != 2:
            raise ValueError("需要非空的 16 位 WAV 音频")
        samples = np.frombuffer(frames, dtype="<i2").reshape(-1, channels)
        self._sd.play(samples, rate, blocking=True)

    def stop(self) -> None:
        if self._sd is None:
            return
        try:
            self._sd.stop()
        except Exception:
            pass


def create_default_player() -> AudioPlayer:
    """按可用性挑选播放器；都没有时退回无声播放器（保持逻辑闭环）。"""
    for player in (SoundDevicePlayer(), WinSoundPlayer()):
        ok, _reason = player.is_available()
        if ok:
            return player
    return NullPlayer()
