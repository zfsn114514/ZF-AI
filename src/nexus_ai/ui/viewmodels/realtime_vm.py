"""实时语音对话的 ViewModel：把服务层的会话 marshal 到 GUI 线程。

服务层（``services.voice.realtime``）**不认识 Qt**：回调从音频线程 /
生成线程发起，这里用 Qt 信号把状态转回 GUI 线程。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from nexus_ai.services.voice.realtime import (
    RealtimeCallbacks,
    RealtimeState,
    RealtimeVoiceSession,
)


class RealtimeVoiceViewModel(QObject):
    """实时语音会话的界面侧包装。"""

    state_changed = Signal(str)          # RealtimeState.*
    partial_changed = Signal(str)        # 识别中的中间结果
    user_text = Signal(str)              # 用户说的一句话
    reply_text = Signal(str)             # 角色回复（流式刷新）
    reply_done = Signal(str)             # 角色回复完成
    failed = Signal(str)                 # 错误
    level_changed = Signal(float)        # 麦克风电平 0..1

    def __init__(
        self,
        voice: object,
        chat: object,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._voice = voice
        self._chat = chat
        self._session: RealtimeVoiceSession | None = None
        self._character_id = ""
        self._history: list = []
        self._tts_options: dict = {}

    # ------------------------------------------------------------------
    @property
    def is_running(self) -> bool:
        return self._session is not None and self._session.is_running

    @property
    def character_id(self) -> str:
        return self._character_id

    def set_character(self, character_id: str, name: str = "") -> None:
        """切换角色：结束当前会话，换人重来。"""
        if self._character_id == character_id:
            return
        self.stop()
        self._character_id = character_id
        self._history = []

    def start(self, character_id: str | None = None) -> bool:
        """开始实时语音对话。"""
        if character_id:
            self.set_character(character_id)
        if not self._character_id:
            self.failed.emit("请先选择一个角色")
            return False
        if self._session is not None:
            self.stop()
        loader = getattr(self._chat, "get_history", None)
        if callable(loader):
            self._history = loader(self._character_id)
        self._session = RealtimeVoiceSession(
            self._voice,
            self._chat,
            self._character_id,
            callbacks=self._callbacks(),
            history=list(self._history),
            tts_options=self._tts_options,
        )
        started = self._session.start()
        if not started:
            self._session = None
        return started

    def stop(self) -> None:
        """结束实时语音会话。"""
        if self._session is not None:
            self._session.stop()
            self._history = self._session.history()
            self._session = None
        self.state_changed.emit(RealtimeState.IDLE)


    def stop_speaking(self) -> None:
        """只停止朗读（不结束会话）。"""
        if self._session is not None:
            self._session.cancel_reply()

    def set_tts_options(self, options: dict) -> None:
        self._tts_options = dict(options)
        if self._session is not None:
            self._session.set_tts_options(options)

    def history(self) -> list:
        if self._session is not None:
            self._history = self._session.history()
        return list(self._history)

    # ------------------------------------------------------------------
    def _callbacks(self) -> RealtimeCallbacks:
        return RealtimeCallbacks(
            on_state=self.state_changed.emit,
            on_partial=self.partial_changed.emit,
            on_user_text=self.user_text.emit,
            on_reply_text=self.reply_text.emit,
            on_reply_done=self.reply_done.emit,
            on_error=self.failed.emit,
            on_level=self.level_changed.emit,
        )
