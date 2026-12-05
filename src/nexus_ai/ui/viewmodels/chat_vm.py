"""聊天 ViewModel：管理当前角色、历史与流式生成状态机。"""
from __future__ import annotations

import time
import uuid
from dataclasses import replace
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from nexus_ai.ui.async_runner import AsyncRunner
from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    ChatMessage,
    ChatService,
)
from nexus_ai.ui.viewmodels.reply_segments import split_reply


class ChatViewModel(QObject):
    history_loading = Signal()
    history_loaded = Signal(list)          # list[ChatMessage]
    message_added = Signal(object)         # ChatMessage（本地用户消息 / 流式占位）
    message_content_changed = Signal(str, str)  # message_id, 新正文（分段回复截取首段）
    stream_started = Signal(str)           # message_id
    stream_chunk = Signal(str, str)        # message_id, delta
    stream_thinking = Signal(str, str)     # message_id, delta (deep-thinking reasoning)
    message_thinking_changed = Signal(str, str)  # message_id, 最终思考内容（重绘用）
    message_attachments_changed = Signal(str, list)  # message_id, 附件列表（AI 表情包）
    stream_finished = Signal(str)          # message_id
    stream_failed = Signal(str)            # error text
    generation_active = Signal(bool)
    _finished_from_service = Signal(str, object)
    _error_from_service = Signal(str, str, str)
    history_cleared = Signal()
    message_removed = Signal(str)          # message_id（重试时清理失败占位）

    def __init__(self, service: ChatService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._finished_from_service.connect(self._apply_finished)
        self._error_from_service.connect(self._apply_error)
        self._runner = AsyncRunner(self)
        self.current_character: Character | None = None
        self.messages: list[ChatMessage] = []
        self.is_generating = False
        self._gen_id: str | None = None
        self._streaming_msg: ChatMessage | None = None
        # 最近一次失败的用户输入与失败占位消息 id（供「重试」使用）
        self.last_failed_text: str = ""
        self._failed_msg_id: str | None = None
        # 分段回复：长回复拆成多条气泡依次出现；token 用于作废过期的定时器
        self._segmentation_enabled = True
        self._segment_max = 4
        self._segments_token = 0
        # 注意：以下回调可能来自任意线程，全部通过 Qt 信号 marshal。
        self._cb_chunk: Callable[[str], None] | None = None
        self._cb_finished: Callable[[ChatMessage], None] | None = None
        self._cb_error: Callable[[str], None] | None = None
        # 组件销毁时取消仍在进行的生成，避免后台定时器在对象销毁后继续回调
        self.destroyed.connect(self._cancel_on_destroy)

    def _cancel_on_destroy(self) -> None:
        gen_id, self._gen_id = self._gen_id, None
        if gen_id is not None:
            try:
                self._service.cancel_generation(gen_id)
            except RuntimeError:
                pass

    # ------------------------------------------------------------------
    # 角色 / 历史
    # ------------------------------------------------------------------
    def set_character(self, character: Character) -> None:
        if self.is_generating:
            self.stop_generation()
        self._segments_token += 1
        self.current_character = character
        self.messages = []
        self.history_loading.emit()

        def _load() -> list[ChatMessage]:
            return self._service.get_history(character.id)

        load_token = self._history_load_token = object()
        self._runner.run(
            _load,
            on_success=lambda rows: self._on_history_loaded(rows) if (
                self.current_character is character and self._history_load_token is load_token
            ) else self.history_loaded.emit(self.messages),
            on_error=lambda err: self.stream_failed.emit(err),
        )

    def reload_confirmed_history(self) -> None:
        """Refresh before the next text send, not in a later GUI callback."""
        if self.current_character is not None:
            self._history_load_token = None
            self._on_history_loaded(self._service.get_history(self.current_character.id))

    def clear_character(self) -> None:
        """清除当前角色上下文（例如最后一个角色被删除时）。"""
        if self.is_generating:
            self.stop_generation()
        self._segments_token += 1
        self.current_character = None
        self.messages = []
        self.history_loading.emit()

    def _on_history_loaded(self, history) -> None:
        self.messages = list(history)
        self.history_loaded.emit(self.messages)

    def clear_history(self) -> None:
        if self.is_generating:
            self.stop_generation()
        self.messages = []
        self.last_failed_text = ""
        self._failed_msg_id = None
        # 业务侧实现了 clear_history（V0.2 约定）则联动删除持久化历史；
        # 未实现（hasattr 探测为 False）时仅清空界面。
        clear = getattr(self._service, "clear_history", None)
        if callable(clear) and self.current_character is not None:
            cid = self.current_character.id

            def _clear() -> None:
                clear(cid)

            self._runner.run(_clear, on_error=lambda err: None)
        self.history_cleared.emit()

    # ------------------------------------------------------------------
    # 生成
    # ------------------------------------------------------------------
    def send(self, text: str, *, attachments: list | None = None) -> bool:
        text = text.strip()
        if not text and not attachments:
            return False
        if self.is_generating or self.current_character is None:
            return False
        # 新的一次发送取代旧的失败记录（retry_last 自身发起的发送亦如此）
        self.last_failed_text = ""
        self._failed_msg_id = None
        user_msg = ChatMessage(
            id=uuid.uuid4().hex[:12],
            role="user",
            content=text,
            timestamp=time.strftime("%H:%M"),
            attachments=list(attachments or []),
        )
        placeholder = ChatMessage(
            id=uuid.uuid4().hex[:12],
            role="assistant",
            content="",
            streaming=True,
            timestamp=time.strftime("%H:%M"),
        )
        self.messages.append(user_msg)
        self.messages.append(placeholder)
        self._streaming_msg = placeholder
        self._set_generating(True)
        self.message_added.emit(user_msg)
        self.message_added.emit(placeholder)
        self.stream_started.emit(placeholder.id)

        character_id = self.current_character.id
        msg_id = placeholder.id

        def _on_chunk(delta: str) -> None:
            try:
                self.stream_chunk.emit(msg_id, delta)
            except RuntimeError:
                pass  # 接收方已销毁（窗口关闭），安全忽略

        def _on_thinking(delta: str) -> None:
            try:
                self.stream_thinking.emit(msg_id, delta)
            except RuntimeError:
                pass  # receiver destroyed (window closed), safe to ignore

        def _on_finished(message: ChatMessage) -> None:
            try:
                self._finished_from_service.emit(msg_id, message)
            except RuntimeError:
                pass

        def _on_error(error: str) -> None:
            try:
                self._error_from_service.emit(msg_id, text, error)
            except RuntimeError:
                pass

        self._gen_id = self._service.send_message(
            character_id,
            list(self.messages[:-2]) + [user_msg],
            text,
            on_chunk=_on_chunk,
            on_thinking=_on_thinking,
            on_finished=_on_finished,
            on_error=_on_error,
            attachments=list(attachments or []),
        )
        return True

    def _apply_finished(self, msg_id: str, message: ChatMessage) -> None:
        if self._streaming_msg is None or self._streaming_msg.id != msg_id:
            return
        target = self._streaming_msg
        content = message.content or ""
        segments = [content]
        if self._segmentation_enabled:
            try:
                segments = split_reply(content, max_segments=self._segment_max)
            except Exception:  # noqa: BLE001 - 拆分失败就按原文显示
                segments = [content]
        if not segments:
            segments = [content]
        target.content = segments[0]
        target.streaming = False
        incoming = list(message.attachments or [])
        if incoming and incoming != list(target.attachments or []):
            target.attachments = incoming
            self.message_attachments_changed.emit(msg_id, incoming)
        self._streaming_msg = None
        self._gen_id = None
        self._set_generating(False)
        # 以服务端最终内容为准重绘一次：重复保护会把"复读"的尾巴截掉，
        # 流式过程中已经上屏的重复段落必须在这里被清掉，否则用户看到的
        # 仍是一条"同一段话重复好几遍"的回复。
        self.message_content_changed.emit(msg_id, segments[0])
        final_thinking = message.thinking or ""
        if final_thinking != target.thinking:
            target.thinking = final_thinking
            self.message_thinking_changed.emit(msg_id, final_thinking)
        self.stream_finished.emit(msg_id)
        if len(segments) > 1:
            # 首段已截断长气泡，其余分段逐条"连发"
            self._persist_segments(target, segments)
            self._schedule_segments(segments)

    # ------------------------------------------------------------------
    # 分段回复
    # ------------------------------------------------------------------
    def set_segmentation(self, enabled: bool, *, max_segments: int = 4) -> None:
        self._segmentation_enabled = bool(enabled)
        self._segment_max = max(2, min(6, int(max_segments)))

    def _persist_segments(self, first: ChatMessage, segments: list[str]) -> None:
        """把分段写回持久化历史，保证下次打开看到的是同样的多条气泡。"""
        persist = getattr(self._service, "record_voice_message", None)
        if not callable(persist) or self.current_character is None:
            return  # Mock / 只读服务：仅界面分段
        cid = self.current_character.id
        snapshot_first = replace(first, content=segments[0], streaming=False)
        extras = [
            ChatMessage(
                id=uuid.uuid4().hex[:12],
                role="assistant",
                content=seg,
                timestamp=time.strftime("%H:%M"),
            )
            for seg in segments[1:]
        ]

        def _work() -> None:
            persist(cid, snapshot_first, update=True)
            for extra in extras:
                persist(cid, extra, update=False)

        self._runner.run(_work, on_error=lambda _err: None)

    def _schedule_segments(self, segments: list[str]) -> None:
        token = self._segments_token
        character = self.current_character

        def add(index: int) -> None:
            try:
                if token != self._segments_token or self.current_character is not character:
                    return
                message = ChatMessage(
                    id=uuid.uuid4().hex[:12],
                    role="assistant",
                    content=segments[index],
                    timestamp=time.strftime("%H:%M"),
                )
                self.messages.append(message)
                self.message_added.emit(message)
                if index + 1 < len(segments):
                    QTimer.singleShot(320, lambda: add(index + 1))
            except RuntimeError:
                pass  # 视图已销毁

        QTimer.singleShot(260, lambda: add(1))

    def insert_message(self, message: ChatMessage) -> bool:
        """插入一条已完整的消息（角色主动开口时用）。重复 id 直接忽略。"""
        if any(existing.id == message.id for existing in self.messages):
            return False
        self.messages.append(message)
        self.message_added.emit(message)
        return True


    def _apply_error(self, msg_id: str, text: str, error: str) -> None:
        if self._streaming_msg is None or self._streaming_msg.id != msg_id:
            return
        self._streaming_msg = None
        self._gen_id = None
        self.last_failed_text = text
        self._failed_msg_id = msg_id
        self._set_generating(False)
        self.stream_failed.emit(error)

    def stop_generation(self) -> None:
        if self._gen_id is not None:
            self._service.cancel_generation(self._gen_id)
        # 状态由 on_finished 回调收敛；这里先乐观更新按钮态
        if self._streaming_msg is not None:
            self._streaming_msg.streaming = False
            self._streaming_msg = None
        self._gen_id = None
        self._set_generating(False)

    # ------------------------------------------------------------------
    # 失败重试
    # ------------------------------------------------------------------
    def remove_message(self, message_id: str) -> None:
        """从会话中移除一条消息（重试路径清理失败占位用）。"""
        self.messages = [m for m in self.messages if m.id != message_id]
        if self._failed_msg_id == message_id:
            self._failed_msg_id = None
        self.message_removed.emit(message_id)

    def retry_last(self) -> bool:
        """重试最近一次失败的发送。

        清理失败的用户消息与占位气泡后按原文重发（气泡由 send 重新添加，
        避免出现重复的用户消息）。返回是否成功发起。
        """
        text = self.last_failed_text
        if not text or self.is_generating or self.current_character is None:
            return False
        failed_id = self._failed_msg_id
        if failed_id is not None:
            # 占位（assistant）与其前面的用户消息一并移除
            idx = next(
                (i for i, m in enumerate(self.messages) if m.id == failed_id), None
            )
            removed_ids: list[str] = []
            if idx is not None and idx > 0 and self.messages[idx - 1].role == "user":
                removed_ids.append(self.messages[idx - 1].id)
            removed_ids.append(failed_id)
            for mid in removed_ids:
                self.remove_message(mid)
        return self.send(text)

    def _set_generating(self, active: bool) -> None:
        self.is_generating = active
        self.generation_active.emit(active)
