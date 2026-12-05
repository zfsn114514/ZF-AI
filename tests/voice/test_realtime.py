"""实时语音对话会话的测试（STT → LLM → TTS + 打断）。

用确定性替身驱动整条链路：不需要麦克风、不需要模型，也不需要声卡，
但把**关键语义**都钉死：

* 识别到一句话 → 交给 LLM；
* LLM 的流式增量 → 断句 → 逐句朗读；
* 用户插话 → 打断播放并取消未完成的生成；
* 状态迁移（聆听 → 思考 → 说话 → 聆听）。
"""
from __future__ import annotations

import threading
import time

import pytest

from nexus_ai.services.voice.realtime import (
    RealtimeCallbacks,
    RealtimeState,
    RealtimeVoiceSession,
    split_for_speech,
)


class FakeVoice:
    """语音服务替身：识别由测试直接注入，朗读记录下来。"""

    def __init__(self) -> None:
        self.partial_cb = None
        self.final_cb = None
        self.error_cb = None
        self.continuous = False
        self.start_calls = 0
        self.spoken: list[str] = []
        self.options: list[dict] = []
        self.stopped = 0
        self._speak_done: list = []
        self._speak_error: list = []
        self._lock = threading.Lock()

    def start_listening(self, on_partial, on_final, on_error, *, continuous=False):
        self.partial_cb = on_partial
        self.final_cb = on_final
        self.error_cb = on_error
        self.continuous = continuous
        self.start_calls += 1
        return "a1b2c3d4"

    def stop_listening(self) -> None:
        self.continuous = False

    def stop_speaking(self) -> None:
        self.stopped += 1

    def speak(self, text, *, on_done=None, on_error=None, **options):
        with self._lock:
            self.spoken.append(text)
            self.options.append(options)
        if on_done is not None:
            self._speak_done.append(on_done)
        if on_error is not None:
            self._speak_error.append(on_error)
        return "speak-1"

    def finish_speech(self) -> None:
        """模拟"这一句念完了"。"""
        with self._lock:
            pending, self._speak_done = self._speak_done, []
        for callback in pending:
            callback()


class FakeChat:
    """聊天服务替身：把流式增量按脚本吐出来。"""

    def __init__(self, chunks=("你好呀", "，今晚的星星很亮。")) -> None:
        self.chunks = list(chunks)
        self.sent: list[str] = []
        self.cancelled: list[str] = []
        self._on_chunk = None
        self._on_finished = None
        self._on_error = None
        self.callbacks: list[tuple] = []
        self._gen = 0

    def send_message(self, character_id, history, text, *, on_chunk=None, on_finished=None, on_error=None):
        self._gen += 1
        generation_id = f"gen-{self._gen}"
        self.sent.append(text)
        self._on_chunk = on_chunk
        self._on_finished = on_finished
        self._on_error = on_error
        self.callbacks.append((on_chunk, on_finished, on_error))
        return generation_id

    def emit(self, chunk: str) -> None:
        if self._on_chunk is not None:
            self._on_chunk(chunk)

    def finish(self, content: str = "") -> None:
        if self._on_finished is not None:
            self._on_finished(type("M", (), {"content": content})())

    def cancel_generation(self, generation_id: str) -> None:
        self.cancelled.append(generation_id)


def _session(voice=None, chat=None, mode="s2s"):
    voice = voice or FakeVoice()
    chat = chat or FakeChat()
    states: list[str] = []
    session = RealtimeVoiceSession(
        voice,
        chat,
        "char-1",
        callbacks=RealtimeCallbacks(on_state=states.append),
        mode=mode,
    )
    return session, voice, chat, states


# ---------------------------------------------------------------------------
# 断句
# ---------------------------------------------------------------------------
def test_split_for_speech_cuts_on_punctuation():
    sentences, tail = split_for_speech("你好呀，今晚的星星很亮")
    assert sentences == ["你好呀，"], "逗号也要断句（流式朗读要尽早开口）"
    assert tail == "今晚的星星很亮"


def test_split_for_speech_returns_full_sentence_when_ended():
    sentences, tail = split_for_speech("你好呀。")
    assert sentences == ["你好呀。"], "标点要保留（语调靠它）"
    assert tail == ""


# ---------------------------------------------------------------------------
# 基本流程
# ---------------------------------------------------------------------------
def test_start_switches_to_listening():
    session, voice, _chat, states = _session()
    assert session.start() is True
    assert session.state == RealtimeState.LISTENING
    assert voice.continuous is True, "实时语音模式必须持续聆听"
    assert RealtimeState.LISTENING in states


def test_turn_mode_listens_once_then_restarts_after_reply():
    session, voice, chat, _states = _session(mode="turn")
    assert session.start() is True
    assert voice.continuous is False, "轮流对话不应持续开麦"

    voice.final_cb("你好")
    chat.emit("回答。")
    chat.finish("回答。")
    voice.finish_speech()

    assert voice.start_calls == 2, "回复播完后应重新开麦听下一句"
    assert voice.continuous is False
    assert session.state == RealtimeState.LISTENING


def test_turn_mode_does_not_restart_after_stop():
    session, voice, chat, _states = _session(mode="turn")
    session.start()
    voice.final_cb("你好")
    chat.emit("回答。")
    chat.finish("回答。")
    session.stop()

    assert voice.start_calls == 1, "用户结束会话后不能自动重新开麦"


def test_final_text_is_sent_to_model():
    session, voice, chat, _states = _session()
    session.start()
    voice.final_cb("今晚的星星很亮")
    assert chat.sent == ["今晚的星星很亮"]
    assert session.state == RealtimeState.THINKING


def test_reply_is_spoken_sentence_by_sentence():
    session, voice, chat, _states = _session()
    session.start()
    voice.final_cb("你好")
    chat.emit("你好呀")
    chat.emit("，今晚的星星很亮。")
    # 断句后应该有句子进入朗读队列
    voice.finish_speech()  # 结束第一句
    assert voice.spoken, "流式回复应该被朗读"
    assert session.state in (RealtimeState.SPEAKING, RealtimeState.LISTENING)


def test_reply_text_is_reported():
    session, voice, chat, _states = _session()
    texts: list[str] = []
    session._cb.on_reply_text = texts.append
    session.start()
    voice.final_cb("你好")
    chat.emit("你好呀")
    assert texts and texts[-1].endswith("你好呀")


def test_history_is_kept_across_turns():
    session, voice, chat, _states = _session()
    session.start()
    voice.final_cb("第一句")
    chat.emit("回答一")
    chat.finish("回答一")
    voice.finish_speech()
    voice.final_cb("第二句")
    assert chat.sent == ["第一句", "第二句"]
    history = session.history()
    assert any(getattr(h, "role", "") == "user" for h in history)
    assert any(getattr(h, "role", "") == "assistant" for h in history)


# ---------------------------------------------------------------------------
# 打断
# ---------------------------------------------------------------------------
def test_user_speaking_while_character_thinks_interrupts():
    """人物还在想的时候用户插话 → 取消生成（否则两轮对话会叠在一起）。"""
    session, voice, chat, _states = _session()
    session.start()
    voice.final_cb("你好")
    assert session.state == RealtimeState.THINKING
    voice.partial_cb("等一下")
    assert chat.cancelled, "插话应该取消未完成的生成"
    assert session.state == RealtimeState.LISTENING


def test_user_speaking_while_character_talks_interrupts():
    """人物说话时用户插话 → 停止播放 + 取消生成。"""
    session, voice, chat, states = _session()
    session.start()
    voice.final_cb("你好")
    chat.emit("我正在说一段很长的话。")
    assert session.state == RealtimeState.SPEAKING, "模型开始说话时状态应是 speaking"

    # 用户插话：识别到中间结果（此时人物还在说）
    voice.partial_cb("等一下")
    assert voice.stopped >= 1, "插话应该停止播放"
    assert chat.cancelled, "插话应该取消未完成的生成"
    assert session.state == RealtimeState.LISTENING


def test_interrupt_does_not_speak_stale_reply():
    session, voice, chat, _states = _session()
    session.start()
    voice.final_cb("你好")
    chat.emit("一段还没说完的话")
    voice.partial_cb("打断")
    # 被取消的生成再吐字也不该被朗读
    chat.emit("更多内容")
    assert not any("打断" in text for text in voice.spoken)


def test_late_asr_callbacks_after_stop_are_ignored():
    session, voice, chat, _states = _session()
    user_texts: list[str] = []
    session._cb.on_user_text = user_texts.append
    session.start()
    partial = voice.partial_cb
    final = voice.final_cb
    session.stop()

    partial("迟到字幕")
    final("迟到识别")

    assert user_texts == []
    assert chat.sent == []
    assert session.history() == []


def test_stop_ends_everything():
    session, voice, chat, _states = _session()
    session.start()
    voice.final_cb("你好")
    chat.emit("回答")
    session.stop()
    assert session.is_running is False
    assert session.state == RealtimeState.IDLE
    assert chat.cancelled, "停止会话应该取消生成"


# ---------------------------------------------------------------------------
# 错误
# ---------------------------------------------------------------------------
def test_error_is_reported():
    session, voice, _chat, states = _session()
    errors: list[str] = []
    session._cb.on_error = errors.append
    session.start()
    voice.error_cb("麦克风被占用")
    assert errors == ["麦克风被占用"]
    assert session.state == RealtimeState.ERROR


def test_start_with_diagnostic_return_fails_and_resets_running():
    class FailedVoice(FakeVoice):
        def start_listening(self, on_partial, on_final, on_error, *, continuous=False):
            self.error_cb = on_error
            on_error("麦克风不可用")
            return "麦克风不可用"

    voice = FailedVoice()
    session, _, _, _ = _session(voice=voice)
    errors: list[str] = []
    session._cb.on_error = errors.append

    assert session.start() is False
    assert session.is_running is False
    assert session.state == RealtimeState.ERROR
    assert errors == ["麦克风不可用"]


def test_start_listener_exception_fails_and_resets_running():
    class BrokenVoice(FakeVoice):
        def start_listening(self, *args, **kwargs):
            raise RuntimeError("设备初始化失败")

    session, _, _, _ = _session(voice=BrokenVoice())
    errors: list[str] = []
    session._cb.on_error = errors.append

    assert session.start() is False
    assert session.is_running is False
    assert session.state == RealtimeState.ERROR
    assert "设备初始化失败" in errors[0]


def test_stopping_speech_returns_to_listening_and_ignores_late_done():
    session, voice, chat, _states = _session()
    session.start()
    voice.final_cb("你好")
    chat.emit("正在播报的一段话。")
    done = voice._speak_done[-1]

    session.cancel_reply()
    done()

    assert session.state == RealtimeState.LISTENING
    assert session.is_running is True


def test_cancelled_generation_callbacks_cannot_pollute_next_turn():
    session, voice, chat, _states = _session()
    errors: list[str] = []
    session._cb.on_error = errors.append
    session.start()
    voice.final_cb("第一轮")
    old_chunk, old_finished, old_error = chat.callbacks[0]

    voice.partial_cb("打断")
    voice.final_cb("第二轮")
    new_chunk, new_finished, _new_error = chat.callbacks[1]
    new_chunk("新回复")
    new_finished(type("M", (), {"content": "新回复"})())
    voice.finish_speech()
    old_chunk("旧回复。")
    old_finished(type("M", (), {"content": "旧完成"})())
    old_error("旧错误")

    assert session.history()[-1].role == "assistant"
    assert [item.content for item in session.history() if item.role == "assistant"] == ["新回复"]
    assert errors == []
    assert voice.spoken == ["新回复"]


def test_interrupted_history_keeps_only_confirmed_sentence():
    session, voice, chat, _ = _session()
    session.start()
    voice.final_cb("问题")
    chat.emit("听完了。还在播放。排队中。")
    chat.finish("听完了。还在播放。排队中。")
    voice.finish_speech()
    late = voice._speak_done[-1]
    voice.partial_cb("打断")
    late()
    assert [m.content for m in session.history()] == ["问题", "听完了。"]


def test_final_only_reply_is_reported_and_spoken_once():
    session, voice, chat, _states = _session()
    replies: list[str] = []
    session._cb.on_reply_text = replies.append
    session.start()
    voice.final_cb("问题")
    chat.finish("完整的最终回答。")

    voice.finish_speech()
    assert replies == ["完整的最终回答。"]
    assert voice.spoken == ["完整的最终回答。"]
    assert [item.content for item in session.history() if item.role == "assistant"] == ["完整的最终回答。"]


def test_start_without_voice_service_fails_gracefully():
    voice = FakeVoice()
    chat = FakeChat()
    session = RealtimeVoiceSession(
        object(),  # 没有 start_listening
        chat,
        "char-1",
    )
    errors: list[str] = []
    session._cb.on_error = errors.append
    assert session.start() is False
    assert errors
    assert session.state == RealtimeState.ERROR
