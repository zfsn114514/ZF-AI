"""纯 Python PCM 工具：不依赖 numpy，供采集、VAD、测试合成音频共用。"""

from __future__ import annotations

import array
import io
import math
import struct
import sys
import wave
from pathlib import Path
from typing import Iterable, Iterator, Sequence

SAMPLE_RATE = 16000


def rms(frame: Sequence[float]) -> float:
    """帧能量（均方根）。空帧返回 0。"""
    if not frame:
        return 0.0
    total = 0.0
    for x in frame:
        total += x * x
    return math.sqrt(total / len(frame))


#: 电平映射到 0..1 时的参考能量（RMS）。
#:
#: 实测普通对话的 RMS 在 0.02~0.20 之间（安静底噪约 0.005），
#: 取 0.22 作为满刻度，再开 0.6 次幂让小声也能看出起伏。
_LEVEL_FULL_SCALE = 0.22
_LEVEL_GAMMA = 0.6


def frame_level(frame: Sequence[float]) -> float:
    """把一帧音频换算成 0..1 的**显示电平**。

    给界面上的语音球用：真实反映"麦克风现在收到多少声音"，
    而不是拿识别文本长度去猜（那在用户开口前永远是 0）。
    """
    energy = rms(frame)
    if energy <= 0.0:
        return 0.0
    scaled = (energy / _LEVEL_FULL_SCALE) ** _LEVEL_GAMMA
    return max(0.0, min(1.0, scaled))


def sine(
    freq: float,
    duration_s: float,
    sample_rate: int = SAMPLE_RATE,
    amplitude: float = 0.4,
) -> array.array:
    """生成正弦波 PCM（float32 语义的 array('f')）。"""
    n = int(duration_s * sample_rate)
    return array.array(
        "f",
        (amplitude * math.sin(2 * math.pi * freq * i / sample_rate) for i in range(n)),
    )


def silence(duration_s: float, sample_rate: int = SAMPLE_RATE) -> array.array:
    return array.array("f", bytes(4 * int(duration_s * sample_rate)))


def concat(*chunks: Sequence[float]) -> array.array:
    out = array.array("f")
    for chunk in chunks:
        out.extend(chunk)
    return out


def frame_iter(
    pcm: Sequence[float], frame_size: int
) -> Iterator[array.array]:
    """把连续 PCM 切成定长帧（末尾不足一帧时丢弃，与实时采集语义一致）。"""
    for start in range(0, len(pcm) - frame_size + 1, frame_size):
        yield array.array("f", pcm[start : start + frame_size])


def frame_size_for(ms: int, sample_rate: int = SAMPLE_RATE) -> int:
    return int(sample_rate * ms / 1000)


def write_wav(path: str | Path, pcm: Sequence[float], sample_rate: int = SAMPLE_RATE) -> Path:
    """把 float PCM 写成 16bit WAV（用于预置音频与真实后端联调）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clamped = (max(-1.0, min(1.0, x)) for x in pcm)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(
            struct.pack(
                f"<{len(pcm)}h",
                *(int(x * 32767) for x in clamped),
            )
        )
    return path


def read_wav(path: str | Path) -> tuple[array.array, int]:
    """读取 WAV 并转换为 [-1.0, 1.0] 的 float PCM。"""
    with wave.open(str(Path(path)), "rb") as handle:
        sample_rate = handle.getframerate()
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        raw = handle.readframes(handle.getnframes())
    if width != 2:
        raise ValueError(f"仅支持 16bit WAV，收到 {width * 8}bit: {path}")
    count = len(raw) // 2
    samples = struct.unpack(f"<{count}h", raw[: count * 2])
    if channels > 1:
        samples = samples[::channels]
    peak = 32768.0
    return array.array("f", (s / peak for s in samples)), sample_rate


def to_int16_bytes(pcm: Iterable[float]) -> bytes:
    """float PCM → 16bit 小端字节流（vosk 需要）。"""
    data = array.array("h", (int(max(-1.0, min(1.0, x)) * 32767) for x in pcm))
    if sys.byteorder == "big":  # pragma: no cover - 仅大端平台
        data.byteswap()
    return data.tobytes()


def resample(pcm: Sequence[float], src_rate: int, dst_rate: int) -> array.array:
    """线性重采样（纯 Python，不引入 numpy）。

    识别后端按 16kHz 工作，而系统 TTS 输出通常是 22.05kHz，
    两者之间需要转换。语音识别对重采样质量不敏感，线性插值足够。
    """
    if src_rate == dst_rate or not pcm:
        return array.array("f", pcm)
    ratio = dst_rate / float(src_rate)
    out_len = max(1, int(len(pcm) * ratio))
    out = array.array("f", bytes(4 * out_len))
    last = len(pcm) - 1
    for index in range(out_len):
        position = index / ratio
        left = int(position)
        if left >= last:
            out[index] = pcm[last]
            continue
        frac = position - left
        out[index] = pcm[left] * (1.0 - frac) + pcm[left + 1] * frac
    return out


def apply_wav_volume(audio: bytes, factor: float) -> bytes:
    """按比例缩放 16bit WAV 的 PCM 数据（原地重写头部，保持格式不变）。

    为什么需要：SAPI 有 ``Volume`` 属性，而模型语音接口只接受文本 / 音色 /
    语速，没有音量参数——用户设置的"朗读音量"必须由客户端自己缩放 PCM，
    否则换成模型后音量设置就静默失效了。

    Args:
        audio: 完整的 WAV 字节（含头部）。
        factor: 0.0 ~ 1.0 的缩放比例；>= 0.999 时原样返回。

    Returns:
        新的 WAV 字节；输入不是 16bit PCM WAV 时原样返回（不破坏音频）。
    """
    factor = max(0.0, min(1.0, float(factor)))
    if factor >= 0.999 or not audio:
        return audio
    try:
        with wave.open(io.BytesIO(audio), "rb") as handle:
            params = handle.getparams()
            frames = handle.readframes(handle.getnframes())
    except Exception:  # noqa: BLE001 - 非 WAV / 损坏数据：交给上层报错
        return audio
    if params.sampwidth != 2 or params.nchannels < 1:
        return audio
    samples = array.array("h")
    samples.frombytes(frames[: len(frames) // 2 * 2])
    if sys.byteorder == "big":  # pragma: no cover - 仅大端平台
        samples.byteswap()
    for index, value in enumerate(samples):
        samples[index] = int(value * factor)
    if sys.byteorder == "big":  # pragma: no cover - 仅大端平台
        samples.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setparams(params)
        handle.writeframes(samples.tobytes())
    return out.getvalue()


__all__ = [
    "SAMPLE_RATE",
    "rms",
    "frame_level",
    "sine",
    "silence",
    "concat",
    "frame_iter",
    "frame_size_for",
    "write_wav",
    "read_wav",
    "to_int16_bytes",
    "resample",
    "apply_wav_volume",
]
