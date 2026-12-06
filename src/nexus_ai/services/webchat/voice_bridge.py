"""网页 / Tauri 界面的实时语音桥。

设计原则：**不重写语音链路**。麦克风采集、识别、朗读仍然由本机的
``RealtimeVoiceSession`` 完成，网页只负责「开始 / 停止 / 显示状态」。
这样 Tauri 窗口、浏览器、PySide6 经典界面用的是同一套语音逻辑，
不会出现「网页版听不到、桌面版正常」这种两套实现漂移。

网页端通过 ``/api/v2/voice/status`` 轮询状态；状态里带最近的对话行、
识别中的字幕和麦克风电平，足够驱动页面上的语音球与字幕。
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from nexus_ai.services.voice.realtime import (
    RealtimeCallbacks,
    RealtimeState,
    RealtimeVoiceSession,
)

logger = logging.getLogger(__name__)

__all__ = ["VoiceBridge"]

_MAX_LINES = 120


class VoiceBridge:
    """把 ``RealtimeVoiceSession`` 包装成线程安全、可轮询的状态机。"""

    def __init__(self, services: Any) -> None:
        self._services = services
        self._lock = threading.RLock()
        self._session: RealtimeVoiceSession | None = None
        self._character_id = ""
        self._character_name = ""
        self._history: list = []
        self._running = False
        self._state = RealtimeState.IDLE
        self._mode = "s2s"
        self._partial = ""
        self._level = 0.0
        self._error = ""
        self._lines: list[dict[str, Any]] = []
        self._launching = False
        self._launch_message = ""
        self._launch_thread: threading.Thread | None = None

    # ------------------------------------------------------------------
    # 对外状态
    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self._lock:
            session = self._session
            running = bool(self._running and session is not None and session.is_running)
            state = session.state if session is not None else self._state
            return {
                "running": running,
                "state": state or RealtimeState.IDLE,
                "character_id": self._character_id,
                "character_name": self._character_name,
                "mode": self._mode,
                "partial": self._partial,
                "level": round(max(0.0, min(1.0, self._level)), 3),
                "error": self._error,
                "lines": list(self._lines),
                "launching": self._launching,
                "launch_message": self._launch_message,
            }

    def start(self, character_id: str) -> dict[str, Any]:
        cid = str(character_id or "").strip()
        if not cid:
            return self._fail("请先选择一个角色")
        chars = getattr(self._services, "characters", None)
        character = None
        if chars is not None:
            try:
                character = chars.get_character(cid)
            except Exception:  # noqa: BLE001 - 角色服务异常按找不到处理
                character = None
        if character is None:
            return self._fail("角色不存在，请刷新后重试")

        # 换人 / 重开前先彻底结束旧会话，避免两路麦克风同时采集。
        self.stop()

        chat = getattr(self._services, "chat", None)
        voice = getattr(self._services, "voice", None)
        if chat is None or voice is None:
            return self._fail("语音或聊天服务不可用")

        history: list = []
        loader = getattr(chat, "get_history", None)
        if callable(loader):
            try:
                history = list(loader(cid) or [])
            except Exception:  # noqa: BLE001
                history = []

        name = str(getattr(character, "name", "") or "角色")
        mode = str(self._setting("voice.mode", "s2s") or "s2s").strip().lower()
        if mode not in ("s2s", "turn"):
            mode = "s2s"
        session = RealtimeVoiceSession(
            voice,
            chat,
            cid,
            callbacks=self._callbacks(),
            history=history,
            tts_options=self._tts_options(character),
            mode=mode,
            # 实时识别后端在 continuous=True 时可能只出 partial、不吐 final；
            # 网页语音改成每句一次性识别，final 后立刻重新开麦。
            continuous=False,
        )
        with self._lock:
            self._session = session
            self._character_id = cid
            self._character_name = name
            self._mode = mode
            self._history = history
            self._lines = []
            self._partial = ""
            self._level = 0.0
            self._error = ""
            self._state = RealtimeState.LISTENING
            self._running = True

        try:
            started = bool(session.start())
        except Exception as exc:  # noqa: BLE001 - 设备异常要变成页面可读提示
            logger.warning("网页语音启动失败：%s", exc)
            started = False
            with self._lock:
                self._error = f"启动语音失败：{exc}"

        with self._lock:
            if not started:
                self._running = False
                self._session = None
                if not self._error:
                    self._error = "语音识别未能启动，请检查麦克风与语音模型"
                self._state = RealtimeState.ERROR
            else:
                self._running = True
        return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            session = self._session
            self._session = None
            self._running = False
            self._state = RealtimeState.IDLE
            self._partial = ""
            self._level = 0.0
        if session is not None:
            try:
                session.stop()
            except Exception:  # noqa: BLE001 - 退出路径不抛异常
                logger.debug("停止网页语音会话失败", exc_info=True)
        return self.status()

    def cancel_reply(self) -> dict[str, Any]:
        with self._lock:
            session = self._session
        if session is not None:
            try:
                session.cancel_reply()
            except Exception:  # noqa: BLE001
                logger.debug("打断网页语音回复失败", exc_info=True)
        return self.status()

    # ------------------------------------------------------------------
    # 本机 Qwen3-TTS 启动（经典界面的「启动本地语音模型」搬到网页）
    # ------------------------------------------------------------------
    def launch_local_model(self) -> dict[str, Any]:
        with self._lock:
            if self._launching:
                return self.status()
            self._launching = True
            self._launch_message = "正在检查本机端口并等待服务就绪…"
            thread = threading.Thread(
                target=self._launch_worker, name="web-voice-qwen", daemon=True
            )
            self._launch_thread = thread
        thread.start()
        return self.status()

    def _launch_worker(self) -> None:
        message = ""
        try:
            from nexus_ai.services.voice.qwen_launcher import local_qwen

            message = str(local_qwen.start())
        except Exception as exc:  # noqa: BLE001 - 结果要展示给页面
            message = f"启动失败：{exc}"
        with self._lock:
            self._launching = False
            self._launch_message = message
            self._launch_thread = None

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _fail(self, message: str) -> dict[str, Any]:
        with self._lock:
            self._error = message
            self._state = RealtimeState.ERROR
            self._running = False
        return self.status()

    def _setting(self, key: str, default: Any) -> Any:
        settings = getattr(self._services, "settings", None)
        if settings is None:
            return default
        try:
            value = settings.get(key, default)
        except Exception:  # noqa: BLE001
            return default
        return default if value is None else value

    def _tts_options(self, character: Any) -> dict[str, Any]:
        voice_name = str(getattr(character, "voice_name", "") or "") or str(
            self._setting("voice.tts_voice", "")
        )
        rate = getattr(character, "voice_rate", None)
        volume = getattr(character, "voice_volume", None)
        if rate is None:
            rate = self._setting("voice.tts_rate", 0)
        if volume is None:
            volume = self._setting("voice.tts_volume", 80)
        backend = str(self._setting("voice.tts_backend", "system") or "system")
        return {
            "voice": voice_name,
            "rate": int(rate or 0),
            "volume": int(volume if volume is not None else 80),
            # 本机 Qwen3-TTS 每句约 20 秒，按逗号切会把一句话拆成十几次合成，
            # 用户就会觉得"半天不理人"；只有系统 SAPI 才按逗号抢首句。
            "split_commas": backend != "model",
        }

    def _callbacks(self) -> RealtimeCallbacks:
        return RealtimeCallbacks(
            on_state=self._on_state,
            on_partial=self._on_partial,
            on_user_text=self._on_user_text,
            on_reply_text=self._on_reply_text,
            on_reply_done=self._on_reply_done,
            on_error=self._on_error,
            on_level=self._on_level,
        )

    def _on_state(self, state: str) -> None:
        with self._lock:
            self._state = state or RealtimeState.IDLE
            if state in (RealtimeState.IDLE, RealtimeState.ERROR):
                self._running = False
                self._level = 0.0
                self._partial = ""

    def _on_partial(self, text: str) -> None:
        text = str(text or "").strip()
        # ASR 在静音/噪声时会吐出 ".."、"," 这类纯标点，别让它出现在页面上。
        if text and not any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in text):
            text = ""
        with self._lock:
            self._partial = text

    def _on_level(self, level: float) -> None:
        with self._lock:
            self._level = max(0.0, min(1.0, float(level)))

    def _on_user_text(self, text: str) -> None:
        text = str(text or "").strip()
        if not text:
            return
        with self._lock:
            self._partial = ""
            self._append_line("user", text)

    def _on_reply_text(self, text: str) -> None:
        with self._lock:
            if self._lines and self._lines[-1].get("role") == "assistant" and not self._lines[-1].get("done"):
                self._lines[-1]["text"] = str(text or "")
            else:
                self._append_line("assistant", str(text or ""))

    def _on_reply_done(self, text: str) -> None:
        with self._lock:
            if self._lines and self._lines[-1].get("role") == "assistant":
                self._lines[-1]["text"] = str(text or self._lines[-1].get("text", ""))
                self._lines[-1]["done"] = True
            elif text:
                self._append_line("assistant", str(text), done=True)

    def _on_error(self, message: str) -> None:
        message = str(message or "语音出错")
        with self._lock:
            self._error = message
            self._state = RealtimeState.ERROR
            self._running = False
            self._level = 0.0
            self._partial = ""
            self._append_line("system", message, done=True)

    def _append_line(self, role: str, text: str, *, done: bool = False) -> None:
        self._lines.append({"role": role, "text": text, "done": done})
        if len(self._lines) > _MAX_LINES:
            del self._lines[: len(self._lines) - _MAX_LINES]
