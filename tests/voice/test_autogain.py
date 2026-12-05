"""语音采集链路的回归测试：自动增益 + 更低的语音判定下限。

背景
----
实测很多 USB 麦克风默认增益很低（安静房间峰值只有 0.005～0.01），
固定阈值 0.015 会把**所有**语音判成静音——用户看到的就是"麦克风没反应"。
现在：绝对下限压低到 0.003，真正的阈值交给"噪声底噪 × 3"的相对规则，
另外采集链路带自动增益（AGC），安静麦也能正常触发。
"""
from __future__ import annotations

import pytest

from nexus_ai.services.voice.recorder import (
    SPEAK_FLOOR,
    AutoGain,
    RecorderConfig,
)
from nexus_ai.services.voice.vad import VAD, SILENCE, SPEECH, SPEECH_START


def test_speak_floor_is_low_enough_for_quiet_mics():
    """绝对下限必须低于常见 USB 麦克风的语音电平。"""
    assert SPEAK_FLOOR <= 0.005


def test_recorder_config_defaults_turn_on_agc():
    config = RecorderConfig()
    assert config.agc is True


# ---------------------------------------------------------------------------
# AutoGain
# ---------------------------------------------------------------------------
def test_autogain_boosts_quiet_signal():
    agc = AutoGain(target=0.3, max_gain=20.0)
    quiet = [0.006 * (1 if i % 2 else -1) for i in range(480)]
    boosted = agc.process(quiet)
    peak = max(abs(x) for x in boosted)
    assert peak > 0.05, "安静信号应被拉起来"
    assert peak <= 1.0, "不能超过满量程"


def test_autogain_never_exceeds_max_gain():
    agc = AutoGain(target=0.3, max_gain=20.0)
    boosted = agc.process([0.0001] * 480)
    assert max(abs(x) for x in boosted) <= 0.0001 * 20.0 + 1e-6


def test_autogain_leaves_loud_signal_alone():
    agc = AutoGain(target=0.3, max_gain=20.0)
    loud = [0.5 * (1 if i % 2 else -1) for i in range(480)]
    boosted = agc.process(loud)
    assert max(abs(x) for x in boosted) == pytest.approx(0.5, rel=0.05)


def test_autogain_handles_empty_frame():
    agc = AutoGain()
    assert agc.process([]) == []


# ---------------------------------------------------------------------------
# VAD
# ---------------------------------------------------------------------------
def test_vad_detects_quiet_speech_with_low_threshold():
    """低阈值下，安静的语音帧应被判成 speech。"""
    vad = VAD(threshold=SPEAK_FLOOR, min_speech_frames=3, silence_frames=8)
    frame = b"".join(
        int(0.008 * (1 if i % 2 else -1) * 32767).to_bytes(2, "little", signed=True)
        for i in range(480)
    )
    verdicts = [vad.feed(frame) for _ in range(6)]
    assert SPEECH_START in verdicts, "安静语音也应触发 speech_start"


def test_vad_still_rejects_pure_silence():
    vad = VAD(threshold=SPEAK_FLOOR, min_speech_frames=3, silence_frames=8)
    frame = b"\x00" * 960
    verdicts = [vad.feed(frame) for _ in range(10)]
    assert SPEECH_START not in verdicts
    assert all(v == SILENCE for v in verdicts)
