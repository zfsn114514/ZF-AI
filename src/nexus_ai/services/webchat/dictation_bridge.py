"""网页 / Tauri 界面的「麦克风听写」桥。

和 :mod:`voice_bridge` 一样不重写语音链路：采集与识别仍由本机
``VoiceService.start_listening`` 完成，这里只把一次性的听写包装成
「开始 → 轮询中间结果 → 落定文本」的状态机，给输入框用。

设计要点：
* **一次性**（``continuous=False``）：说完一句自动收尾，不进入对话；
* 与实时语音互斥：``VoiceService`` 同一时刻只允许一路麦克风，若语音页正在
  通话，``start`` 会拿到空串，这里翻译成可读提示；
* 识别结果只回填输入框，**不自动发送**——由用户确认后按回车。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["DictationBridge"]

#: 说完一句后保留结果的时间，超过就复位（防止下次开麦带出上一句）
_RESULT_TTL = 30.0


class DictationBridge:
    """把 ``VoiceService`` 的一次性听写包装成可轮询状态。"""

    def __init__(self, services: Any, server: Any = None) -> None:
        self._services = services
        self._server = server
        self._lock = threading.RLock()
        self._state = "idle"  # idle / listening / done / error
        self._partial = ""
        self._text = ""
        self._error = ""
        self._listen_id = ""
        self._finished_at = 0.0
        self._level = 0.0

    # ------------------------------------------------------------------
    # 对外
    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self._lock:
            if (
                self._state == "done"
                and self._finished_at
                and time.monotonic() - self._finished_at > _RESULT_TTL
            ):
                self._reset_locked()
            return {
                "state": self._state,
                "partial": self._partial,
                "text": self._text,
                "error": self._error,
                "level": round(max(0.0, min(1.0, self._level)), 3),
            }

    def start(self) -> dict[str, Any]:
        voice = getattr(self._services, "voice", None)
        if voice is None:
            return self._fail("语音服务不可用")

        bridge = None
        server = getattr(self, "_server", None)
        if server is not None:
            bridge = getattr(server, "_voice_bridge", None)
        if bridge is not None:
            try:
                if bridge.status().get("running"):
                    return self._fail("实时语音正在使用麦克风，先结束语音对话")
            except Exception:  # noqa: BLE001 - 状态读取失败不影响听写
                pass

        with self._lock:
            if self._state == "listening":
                return self.status()  # 幂等：已经在听
            self._reset_locked()
            self._state = "listening"

        try:
            started = voice.start_listening(
                self._on_partial,
                self._on_final,
                self._on_error,
                continuous=False,
                on_level=self._on_level,
            )
        except Exception as exc:  # noqa: BLE001 - 设备异常要变成页面可读提示
            logger.warning("麦克风听写启动失败：%s", exc)
            return self._fail(f"启动麦克风失败：{exc}")

        # 返回值语义（见 VoiceService.start_listening 文档）：
        # 8 位十六进制 = 成功；空串 = 已在聆听；其它文本 = 失败原因
        if started and len(started) == 8 and all(c in "0123456789abcdef" for c in started):
            with self._lock:
                self._listen_id = started
            return self.status()
        if not started:
            return self._fail("麦克风正被另一个语音入口占用")
        return self._fail(str(started))

    def stop(self) -> dict[str, Any]:
        voice = getattr(self._services, "voice", None)
        with self._lock:
            was_listening = self._state == "listening"
        if voice is not None and was_listening:
            try:
                voice.stop_listening()
            except Exception:  # noqa: BLE001 - 停止失败不影响返回
                logger.debug("停止听写失败", exc_info=True)
        with self._lock:
            if self._state == "listening":
                self._state = "done" if self._text else "idle"
                self._finished_at = time.monotonic()
        return self.status()

    def speak_text(self, text: str, character_id: str = "") -> dict[str, Any]:
        """朗读一段文本（气泡右侧的喇叭按钮）。"""
        text = str(text or "").strip()
        if not text:
            return {"ok": False, "error": "没有可朗读的文本"}
        voice = getattr(self._services, "voice", None)
        if voice is None:
            return {"ok": False, "error": "语音服务不可用"}
        ok, reason = voice.tts_available()
        if not ok:
            return {"ok": False, "error": reason or "朗读不可用"}

        character = None
        chars = getattr(self._services, "characters", None)
        if chars is not None and character_id:
            try:
                character = chars.get_character(str(character_id))
            except Exception:  # noqa: BLE001 - 角色不存在就回落全局音色
                character = None

        voice_name = str(getattr(character, "voice_name", "") or "") or str(
            self._setting("voice.tts_voice", "")
        )
        rate = getattr(character, "voice_rate", None)
        if rate is None:
            rate = self._setting("voice.tts_rate", 0)
        volume = getattr(character, "voice_volume", None)
        if volume is None:
            volume = self._setting("voice.tts_volume", 80)
        try:
            speak_id = voice.speak(
                text, voice=voice_name, rate=int(rate or 0), volume=int(volume or 80)
            )
        except Exception as exc:  # noqa: BLE001 - 朗读失败要回传给页面
            return {"ok": False, "error": f"朗读失败：{exc}"}
        if not speak_id:
            return {"ok": False, "error": "朗读未能启动，检查语音引擎设置"}
        return {"ok": True, "speak_id": speak_id}

    def speak_progress(self) -> dict[str, Any]:
        """气泡朗读进度快照（没有朗读时返回 ``running: False``）。"""
        voice = getattr(self._services, "voice", None)
        snapshot = getattr(voice, "speech_state", None)
        if not callable(snapshot):
            return {"running": False, "speak_id": "", "phase": "idle", "index": 0, "total": 0, "elapsed": 0.0}
        try:
            return dict(snapshot())
        except Exception:  # noqa: BLE001 - 进度拿不到不该影响界面
            return {"running": False, "speak_id": "", "phase": "idle", "index": 0, "total": 0, "elapsed": 0.0}

    # ------------------------------------------------------------------
    # 回调
    # ------------------------------------------------------------------
    def _on_partial(self, text: str) -> None:
        text = str(text or "").strip()
        # ASR 在静音/噪声里会吐 ".."、"," 这类纯标点
        if text and not any(ch.isalnum() or "\u4e00" <= ch <= "\u9fff" for ch in text):
            text = ""
        with self._lock:
            if self._state == "listening":
                self._partial = text

    def _on_final(self, text: str) -> None:
        with self._lock:
            self._text = str(text or "").strip()
            self._partial = ""
            self._state = "done"
            self._finished_at = time.monotonic()

    def _on_error(self, message: str) -> None:
        with self._lock:
            self._error = str(message or "识别失败")
            self._state = "error"
            self._finished_at = time.monotonic()

    def _on_level(self, level: float) -> None:
        with self._lock:
            self._level = max(0.0, min(1.0, float(level)))

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _fail(self, message: str) -> dict[str, Any]:
        with self._lock:
            self._state = "error"
            self._error = str(message)
            self._partial = ""
            self._finished_at = time.monotonic()
        return self.status()

    def _reset_locked(self) -> None:
        self._state = "idle"
        self._partial = ""
        self._text = ""
        self._error = ""
        self._listen_id = ""
        self._finished_at = 0.0
        self._level = 0.0

    def _setting(self, key: str, default: Any) -> Any:
        settings = getattr(self._services, "settings", None)
        if settings is None:
            return default
        try:
            value = settings.get(key, default)
        except Exception:  # noqa: BLE001
            return default
        return default if value is None else value
