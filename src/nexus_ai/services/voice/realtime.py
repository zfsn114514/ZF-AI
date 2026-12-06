"""实时语音对话会话（STT → LLM → TTS，可打断）。

流水线
------
::

    麦克风 ──► VAD ──► STT ──► LLM（流式） ──► 断句 ──► TTS ──► 播放
       ▲                                            │
       └──────────── 用户插话 → 打断播放/取消生成 ◄─┘

设计要点
--------
* **各模块解耦**：本模块只做编排（编排层），识别/合成/播放都在
  ``services.voice`` 里，LLM 在 ``services.chat`` 里，**不碰 Qt**。
* **打断（barge-in）**：人物说话期间只要检测到用户开始说话，就
  立刻停止播放、取消未完成的生成，把用户新说的话当作下一轮对话。
* **流式朗读**：LLM 的增量文本按标点切成句子，一句合成完就播，
  不必等整段生成结束。
* **线程安全**：识别回调来自音频线程，LLM 回调来自生成线程，
  内部用锁保护队列与状态。
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, replace
from typing import Callable, Protocol, runtime_checkable

from nexus_ai.core.models import ChatMessage

logger = logging.getLogger(__name__)

__all__ = [
    "RealtimeState",
    "RealtimeCallbacks",
    "RealtimeVoiceSession",
    "split_for_speech",
]

#: 句子边界（中英文标点 + 换行）——逗号也算，因为流式朗读要尽早开口
_SENTENCE_END = re.compile(r"[。！？!?；;，,、\n]")

#: 强句子边界：本地大模型 TTS 每合成一句要 20 秒左右，按逗号切会把
#: 一段几十字的回复拆成十几次请求，用户就会觉得"半天不理人"。
_STRONG_SENTENCE_END = re.compile(r"[。！？!?；;\n]")

#: 句子最短长度（太短的碎片不单独朗读，避免"嗯"这种噪声被念出来）
_MIN_SENTENCE_CHARS = 2

#: 语音模式附加指令：TTS 很慢，先让模型说短句，避免动作描写被念出来。
_VOICE_STYLE_INSTRUCTION = (
    "【语音通话模式】现在是在实时语音通话，不是在打字聊天。"
    "只准回一句很短的话，最多 12 个字，直接回应对方。"
    "不要写动作描写、括号旁白、颜文字、表情符号或英文拟声词。"
)


#: 朗读文本最长字数——本地 Qwen TTS 每多一个字就多几秒，语音只念重点。
VOICE_SPEAK_MAX_CHARS = 20


def shorten_for_speech(text: str, max_chars: int = VOICE_SPEAK_MAX_CHARS) -> str:
    """把朗读文本压到一句话以内；界面仍显示完整回复。"""
    text = clean_for_speech(text)
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    for sep in ("。", "！", "？", "；", "，", ",", "!", "?", ";", "、", " "):
        idx = cut.rfind(sep)
        if idx >= 6:
            cut = cut[:idx]
            break
    return cut.rstrip("。！？；，,!?;、 ").strip()


def clean_for_speech(text: str) -> str:
    """去掉不适合朗读的内容（动作旁白、Markdown、表情符号等）。

    只影响朗读，不改界面上显示的原文。模型偶尔会输出
    ``(歪头吐舌头)``、``&meow`` 这类内容，TTS 会照读，既慢又怪。
    """
    text = str(text or "")
    # 括号里的动作/旁白：中文、英文括号都去掉（最多匹配 100 字，避免跨句）
    text = re.sub(r"[（(][^）)]{0,100}[）)]", "", text)
    # Markdown / 装饰符号
    text = re.sub(r"[*_~`#>\[\]{}|]", "", text)
    # 英文实体/拟声词：&meow、&amp; 之类
    text = re.sub(r"&[A-Za-z][A-Za-z0-9]*;?", "", text)
    # 常见表情与颜文字符号（保留中文、英文、数字和基本标点）
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" \t\r\n，,、；;：:")


class RealtimeState:
    """实时语音会话的状态（普通字符串常量，便于直接显示在 UI 上）。"""

    IDLE = "idle"          # 未开始
    LISTENING = "listening"  # 正在听用户说话
    THINKING = "thinking"    # 模型正在想
    SPEAKING = "speaking"    # 人物正在说
    ERROR = "error"          # 出错了


@runtime_checkable
class _ChatLike(Protocol):
    """会话用到的聊天服务能力（真实实现与测试替身都满足）。"""

    def send_message(
        self,
        character_id: str,
        history: list,
        text: str,
        *,
        on_chunk: Callable[[str], None] | None = None,
        on_finished: Callable[[object], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> str: ...

    def cancel_generation(self, generation_id: str) -> None: ...


@dataclass
class RealtimeCallbacks:
    """会话对外的回调（全部可缺省；由 UI 层负责 marshal 到 GUI 线程）。"""

    on_state: Callable[[str], None] | None = None
    on_partial: Callable[[str], None] | None = None
    on_user_text: Callable[[str], None] | None = None
    on_reply_text: Callable[[str], None] | None = None
    on_reply_done: Callable[[str], None] | None = None
    on_error: Callable[[str], None] | None = None
    #: 麦克风电平（0..1），用于界面上的语音球
    on_level: Callable[[float], None] | None = None


@dataclass
class _Reply:
    """一次生成的状态。"""

    token: int = 0
    generation_id: str = ""
    text: str = ""
    pending: str = ""   # 还没到句子边界的尾巴
    cancelled: bool = False
    confirmed: ChatMessage | None = None
    active_chunk: object | None = None
    finished: bool = False


def split_for_speech(
    text: str, *, split_commas: bool = True
) -> tuple[list[str], str]:
    """把增量文本切成"可以朗读的整句"和"剩下的尾巴"。

    标点**保留**在句子里（语调靠它）。``split_commas=True`` 时逗号也算
    断句点，流式朗读能尽早开口；本地大模型 TTS 很慢，调用方应传
    ``False``，只在句号/问号/感叹号等强边界断句，避免一句话被拆成
    十几次 20 秒的合成请求。

    Returns:
        ``(句子列表, 剩余尾巴)``。
    """
    if not text:
        return [], ""
    sentences: list[str] = []
    start = 0
    pattern = _SENTENCE_END if split_commas else _STRONG_SENTENCE_END
    for match in pattern.finditer(text):
        chunk = text[start : match.end()].strip()
        if chunk:
            sentences.append(chunk)
        start = match.end()
    tail = text[start:]
    return sentences, tail


class RealtimeVoiceSession:
    """一次实时语音对话。

    Args:
        voice: 语音服务（识别 + 朗读）。
        chat: 聊天服务（LLM）。
        character_id: 当前人物。
        callbacks: 对外回调。
        history: 已有对话历史（会随轮次累积）。
        tts_options: 朗读参数（音色 / 语速 / 音量）。
    """

    def __init__(
        self,
        voice: object,
        chat: _ChatLike,
        character_id: str,
        *,
        callbacks: RealtimeCallbacks | None = None,
        history: list | None = None,
        tts_options: dict | None = None,
        mode: str = "s2s",
        continuous: bool | None = None,
    ) -> None:
        self._voice = voice
        self._chat = chat
        self._character_id = character_id
        self._cb = callbacks or RealtimeCallbacks()
        self._history: list = list(history or [])
        self._tts_options = dict(tts_options or {})
        # 本地大模型 TTS 每句 20 秒左右：默认不按逗号切，避免一句话拆成十几次合成。
        self._split_commas = bool(self._tts_options.pop("split_commas", True))
        self._mode = mode if mode in ("s2s", "turn") else "s2s"
        #: 默认沿用 ASR 的持续聆听；网页语音桥会显式传 ``False``，改成
        #: "每句一次性识别 + final 后立刻重新开麦"，避免某些实时识别后端
        #: 在连续模式下一直出 partial、永远不吐 final。
        self._listen_continuous = (
            self._mode == "s2s" if continuous is None else bool(continuous)
        )
        #: s2s 且非连续识别时，一句话结束后马上重新开麦，保证可以插话。
        self._auto_relisten = self._mode == "s2s" and not self._listen_continuous

        self._lock = threading.RLock()
        self._state = RealtimeState.IDLE
        self._running = False
        self._reply = _Reply()
        self._reply_sequence = 0
        self._speech_queue: deque[str] = deque()
        self._speaking = False
        self._last_user_text = ""
        self._barge_at = 0.0

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(self) -> bool:
        """开始实时语音对话（持续聆听）。"""
        with self._lock:
            if self._running:
                return False
            self._running = True
            self._starting = True
            self._start_error: str | None = None
            self._reply = _Reply()
            self._speech_queue.clear()
            self._speaking = False
        self._set_state(RealtimeState.LISTENING)
        listen = getattr(self._voice, "start_listening", None)
        if not callable(listen):
            self._fail_start("语音服务不可用")
            return False
        try:
            try:
                listen_id = listen(
                    self._on_partial,
                    self._on_final,
                    self._on_error,
                    continuous=self._listen_continuous,
                    on_level=self._on_level,
                )
            except TypeError:
                # 旧版语音服务不认识 on_level —— 不影响会话，只是没有电平显示
                listen_id = listen(
                    self._on_partial,
                    self._on_final,
                    self._on_error,
                    continuous=self._listen_continuous,
                )
        except Exception as exc:  # noqa: BLE001 - 设备初始化失败需转为界面错误
            self._fail_start(f"启动语音识别失败：{exc}")
            return False
        if not listen_id:
            self._fail_start("语音识别未能启动")
            return False
        with self._lock:
            self._starting = False
            start_error = self._start_error
        if start_error:
            self._fail_start(start_error)
            return False
        if not isinstance(listen_id, str):
            self._fail_start(str(listen_id))
            return False
        if not listen_id.strip():
            self._fail_start("语音识别未能启动")
            return False
        is_service_id = len(listen_id) == 8 and all(
            char in "0123456789abcdefABCDEF" for char in listen_id
        )
        is_legacy_id = listen_id.startswith("listen-")
        if not is_service_id and not is_legacy_id:
            self._fail_start(listen_id)
            return False
        with self._lock:
            return self._running

    def _fail_start(self, message: str) -> None:
        with self._lock:
            self._running = False
        stopper = getattr(self._voice, "stop_listening", None)
        if callable(stopper):
            try:
                stopper()
            except Exception:  # noqa: BLE001
                pass
        self._emit_error(message)

    def _restart_listening(self) -> None:
        """轮流对话：上一轮回复播完后重新开麦。

        只允许 turn 模式、会话仍在运行、且没有排队/正在播放的语音时调用，
        避免和 barge-in / stop 竞态时重复开麦。
        """
        with self._lock:
            if not self._running or self._listen_continuous:
                return
            # turn 模式必须等这一轮彻底说完再开麦；s2s 允许边说边听（插话）。
            if self._mode == "turn" and (self._speaking or self._speech_queue):
                return
        listen = getattr(self._voice, "start_listening", None)
        if not callable(listen):
            self._emit_error("语音服务不可用")
            return
        try:
            try:
                listen_id = listen(
                    self._on_partial,
                    self._on_final,
                    self._on_error,
                    continuous=False,
                    on_level=self._on_level,
                )
            except TypeError:
                listen_id = listen(
                    self._on_partial,
                    self._on_final,
                    self._on_error,
                    continuous=False,
                )
        except Exception as exc:  # noqa: BLE001
            self._emit_error(f"重新开始聆听失败：{exc}")
            return
        if not listen_id:
            self._emit_error("重新开始聆听失败，请检查麦克风")
            return
        ok = isinstance(listen_id, str) and (
            (len(listen_id) == 8 and all(c in "0123456789abcdefABCDEF" for c in listen_id))
            or listen_id.startswith("listen-")
        )
        if not ok:
            self._emit_error(str(listen_id))
            return
        self._set_state(RealtimeState.LISTENING)

    def _on_level(self, level: float) -> None:
        """麦克风电平（0..1）——转发给界面上的语音球。"""
        callback = getattr(self._cb, "on_level", None)
        if callback is None:
            return
        try:
            callback(float(level))
        except Exception:  # noqa: BLE001 - 电平只是装饰，不能影响会话
            pass

    def stop(self) -> None:
        """结束实时语音对话（停止聆听、停止播放、取消生成）。"""
        with self._lock:
            if not self._running:
                return
            self._running = False
        stopper = getattr(self._voice, "stop_listening", None)
        if callable(stopper):
            try:
                stopper()
            except Exception:  # noqa: BLE001
                pass
        self.cancel_reply()
        self._set_state(RealtimeState.IDLE)

    def cancel_reply(self) -> None:
        """打断当前回复（停止播放 + 取消未完成的生成）。"""
        with self._lock:
            reply = self._reply
            reply.cancelled = True
            self._reply_sequence += 1
            self._reply = _Reply(token=self._reply_sequence)
            self._speech_queue.clear()
            self._speaking = False
            running = self._running
        stop_speaking = getattr(self._voice, "stop_speaking", None)
        if callable(stop_speaking):
            try:
                stop_speaking()
            except Exception:  # noqa: BLE001
                pass
        if reply.generation_id:
            try:
                self._chat.cancel_generation(reply.generation_id)
            except Exception:  # noqa: BLE001
                pass
        if running:
            self._set_state(RealtimeState.LISTENING)

    def set_tts_options(self, options: dict) -> None:
        """更新朗读参数（音色 / 语速 / 音量）。"""
        with self._lock:
            self._tts_options = dict(options or {})
            self._split_commas = bool(self._tts_options.pop("split_commas", True))

    def history(self) -> list:
        with self._lock:
            return list(self._history)

    # ------------------------------------------------------------------
    # 识别回调（音频线程）
    # ------------------------------------------------------------------
    def _on_partial(self, text: str) -> None:
        """识别中的中间结果——同时也是"用户开始说话"的信号。"""
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            if not self._running:
                return
            # 刚说完一句时，麦克风可能还残留尾音；1 秒内不当作插话，
            # 否则 s2s 一开麦就会把刚发出的回复立刻取消。
            if self._auto_relisten and time.monotonic() - self._barge_at < 1.0:
                return
        # 人物正在说话 **或正在想** 时用户开口 → 打断
        if self._state in (RealtimeState.SPEAKING, RealtimeState.THINKING):
            self._barge_in()
        with self._lock:
            self._barge_at = time.monotonic()
        if self._cb.on_partial is not None:
            try:
                self._cb.on_partial(text)
            except Exception:  # noqa: BLE001
                pass

    def _on_final(self, text: str) -> None:
        """一句话说完 → 交给 LLM。"""
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            running = self._running
            if not running:
                return
            self._last_user_text = text
            self._barge_at = time.monotonic()
        if self.state in (RealtimeState.THINKING, RealtimeState.SPEAKING):
            self.cancel_reply()
        if self._cb.on_user_text is not None:
            try:
                self._cb.on_user_text(text)
            except Exception:  # noqa: BLE001
                pass
        if not running:
            return
        self._set_state(RealtimeState.THINKING)
        self._request_reply(text)
        # s2s：不等回复说完，立刻重新开麦，用户随时可以插话。
        if self._auto_relisten:
            self._restart_listening()

    def _on_error(self, message: str) -> None:
        with self._lock:
            if not self._running:
                return
            if self._starting:
                self._start_error = message
                return
            self._running = False
        stopper = getattr(self._voice, "stop_listening", None)
        if callable(stopper):
            try:
                stopper()
            except Exception:  # noqa: BLE001
                pass
        self.cancel_reply()
        self._emit_error(message)

    # ------------------------------------------------------------------
    # LLM 回调（生成线程）
    # ------------------------------------------------------------------
    def _request_reply(self, text: str) -> None:
        user_message = ChatMessage(
            id=uuid.uuid4().hex[:12],
            role="user",
            content=text,
            timestamp=time.strftime("%H:%M"),
        )
        recorder = getattr(self._chat, "record_voice_message", None)
        with self._lock:
            if not self._running:
                return
            if recorder is not None:
                recorder(self._character_id, user_message)
            self._history.append(user_message)
            # 只在发给模型时带上语音短句约束，不写进会话历史，避免影响文字聊天。
            history = [
                ChatMessage(
                    id="voice-style",
                    role="system",
                    content=_VOICE_STYLE_INSTRUCTION,
                    timestamp="",
                ),
                *self._history,
            ]
            self._reply_sequence += 1
            reply = _Reply(token=self._reply_sequence)
            self._reply = reply

        def _on_chunk(delta: str) -> None:
            self._on_reply_chunk(reply.token, delta)

        def _on_finished(message: object) -> None:
            self._on_reply_finished(reply.token, getattr(message, "content", "") or "")

        def _on_error(message: str) -> None:
            self._on_reply_error(reply.token, message)

        try:
            generation_id = self._chat.send_message(
                self._character_id,
                history,
                text,
                on_chunk=_on_chunk,
                on_finished=_on_finished,
                on_error=_on_error,
                **({"persist_history": False} if recorder is not None else {}),
            )
        except Exception as exc:  # noqa: BLE001 - 失败要转成错误状态
            self._emit_error(f"请求模型失败：{exc}")
            return
        with self._lock:
            if self._reply is reply and not reply.cancelled:
                reply.generation_id = str(generation_id)
            else:
                self._chat.cancel_generation(generation_id)

    def _is_current_reply(self, token: int) -> bool:
        with self._lock:
            return self._running and self._reply.token == token and not self._reply.cancelled

    def _on_reply_error(self, token: int, message: str) -> None:
        if self._is_current_reply(token):
            self._emit_error(message)

    def _on_reply_chunk(self, token: int, delta: str) -> None:
        if not delta:
            return
        with self._lock:
            reply = self._reply
            if not self._running or reply.token != token or reply.cancelled:
                return
            reply.text += delta
            text = reply.text
        if self._cb.on_reply_text is not None:
            try:
                self._cb.on_reply_text(text)
            except Exception:  # noqa: BLE001
                pass
        # 断句 → 逐句朗读
        with self._lock:
            if not self._running or self._reply is not reply or reply.cancelled:
                return
            reply.pending += delta
            pending = reply.pending
            split_commas = self._split_commas
        sentences, tail = split_for_speech(pending, split_commas=split_commas)
        # 朗读前清掉动作旁白/表情符号；空句直接丢弃，别让 TTS 念括号。
        sentences = [s for s in (clean_for_speech(x) for x in sentences) if s]
        if not sentences:
            return
        with self._lock:
            if self._reply is not reply or reply.cancelled:
                return
            reply.pending = tail
            self._speech_queue.extend(sentences)
        self._pump_speech()

    def _on_reply_finished(self, token: int, final_text: str) -> None:
        with self._lock:
            reply = self._reply
            if not self._running or reply.token != token or reply.cancelled:
                return
            if reply.finished:
                return
            reply.finished = True
            tail = reply.pending
            reply.pending = ""
            has_streamed_text = bool(reply.text)
            if final_text and not reply.text:
                reply.text = final_text
            reply_text = reply.text
        if not tail.strip() and not has_streamed_text and reply_text:
            tail = reply_text
        tail = clean_for_speech(tail)
        if tail.strip():
            with self._lock:
                if self._reply is not reply or reply.cancelled:
                    return
                self._speech_queue.append(tail)
        if not has_streamed_text and reply_text and self._cb.on_reply_text is not None:
            try:
                self._cb.on_reply_text(reply_text)
            except Exception:  # noqa: BLE001
                pass
        if self._cb.on_reply_done is not None:
            try:
                self._cb.on_reply_done(final_text or reply_text)
            except Exception:  # noqa: BLE001
                pass
        self._pump_speech()
        with self._lock:
            if self._is_current_reply(token) and not self._speaking:
                self._set_state(RealtimeState.LISTENING)
        if (
            not self._speech_queue
            and not self._speaking
            and self._mode == "turn"
        ):
            self._restart_listening()

    # ------------------------------------------------------------------
    # 朗读与打断
    # ------------------------------------------------------------------
    def _pump_speech(self) -> None:
        """从队列里取下一句来播（上一句播完才取下一句）。"""
        with self._lock:
            if self._speaking or not self._speech_queue:
                return
            sentence = self._speech_queue.popleft()
            reply = self._reply
            self._speaking = True
            chunk = reply.active_chunk = object()
        speak = getattr(self._voice, "speak", None)
        if not callable(speak):
            with self._lock:
                self._speaking = False
            return
        self._set_state(RealtimeState.SPEAKING)
        options = dict(self._tts_options)
        spoken = shorten_for_speech(sentence)
        if not spoken:
            spoken = sentence
        try:
            speak(
                spoken,
                on_done=lambda: self._on_speech_done(reply.token, chunk, sentence),
                on_error=lambda message: self._on_speech_error(reply.token, message),
                **options,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("朗读失败：%s", exc)
            self._on_speech_error(reply.token, str(exc))

    def _on_speech_done(self, token: int, chunk: object, sentence: str) -> None:
        with self._lock:
            if not self._running or self._reply.token != token:
                return
            reply = self._reply
            if chunk is not reply.active_chunk:
                return
            reply.active_chunk = None
            prev = reply.confirmed
            message = (replace(prev, content=prev.content + sentence) if prev else
                       ChatMessage(id=uuid.uuid4().hex[:12], role="assistant", content=sentence,
                                   timestamp=time.strftime("%H:%M")))
            recorder = getattr(self._chat, "record_voice_message", None)
            if recorder is not None:
                recorder(self._character_id, message, update=prev is not None)
            if prev is None:
                self._history.append(message)
            else:
                self._history[-1] = message
            reply.confirmed = message
            self._speaking = False
            has_more = bool(self._speech_queue)
        if has_more:
            self._pump_speech()
            return
        if reply.finished:
            # turn 模式：这一轮彻底说完，重新开麦听下一句；s2s 已经提前开麦。
            if self._mode == "turn":
                self._restart_listening()
        self._set_state(RealtimeState.LISTENING if reply.finished else RealtimeState.THINKING)

    def _on_speech_error(self, token: int, message: str) -> None:
        with self._lock:
            if not self._running or self._reply.token != token:
                return
        self.cancel_reply()
        self._emit_error(message)

    def _barge_in(self) -> None:
        """用户插话：停止播放、取消生成，回到聆听状态。"""
        logger.info("检测到用户插话，打断当前回复")
        self.cancel_reply()
        self._set_state(RealtimeState.LISTENING)

    # ------------------------------------------------------------------
    # 状态与错误
    # ------------------------------------------------------------------
    def _set_state(self, state: str) -> None:
        with self._lock:
            if self._state == state:
                return
            self._state = state
        if self._cb.on_state is not None:
            try:
                self._cb.on_state(state)
            except Exception:  # noqa: BLE001
                pass

    def _emit_error(self, message: str) -> None:
        logger.warning("实时语音会话错误：%s", message)
        self._set_state(RealtimeState.ERROR)
        if self._cb.on_error is not None:
            try:
                self._cb.on_error(message)
            except Exception:  # noqa: BLE001
                pass
        self._set_state(RealtimeState.LISTENING if self.is_running else RealtimeState.ERROR)
