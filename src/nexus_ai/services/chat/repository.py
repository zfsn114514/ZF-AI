"""聊天消息仓库协议与内存兜底实现。

Agent 02 的 SQLite 仓库就绪后，由工厂切换为 ``ChatRepository`` 的 SQLite
实现——本模块只定义协议与兜底，不关心存储细节。
"""
from __future__ import annotations

import time
import uuid
from typing import Protocol, runtime_checkable

from nexus_ai.core.models import ChatMessage


def _now_hhmm() -> str:
    return time.strftime("%H:%M")


def new_message_id() -> str:
    return uuid.uuid4().hex[:12]


@runtime_checkable
class ChatRepository(Protocol):
    """聊天消息仓库协议。

    约定：每条消息通过 ``(chat_id, message_id)`` 定位，其中 chat_id 即
    character_id（当前版本每个角色一条会话）。
    """

    def get_history(self, chat_id: str) -> list[ChatMessage]: ...

    def append(self, chat_id: str, message: ChatMessage) -> ChatMessage: ...

    def update(self, chat_id: str, message: ChatMessage) -> None: ...

    def delete(self, chat_id: str, message_id: str) -> None: ...

    def clear(self, chat_id: str) -> None: ...

    # 上下文压缩摘要（可选能力：缺省方法时聊天服务退化为进程内缓存）。
    def load_context_summary(self, chat_id: str) -> dict | None: ...

    def save_context_summary(
        self,
        chat_id: str,
        *,
        text: str,
        covered_message_id: str,
        covered_count: int,
    ) -> None: ...

    def clear_context_summary(self, chat_id: str) -> None: ...


class InMemoryChatRepository:
    """内存兜底仓库：进程内 dict 存储，线程安全。"""

    def __init__(self) -> None:
        self._store: dict[str, list[ChatMessage]] = {}
        self._summaries: dict[str, dict] = {}
        self._lock = __import__("threading").RLock()

    def get_history(self, chat_id: str) -> list[ChatMessage]:
        with self._lock:
            return list(self._store.get(chat_id, []))

    def append(self, chat_id: str, message: ChatMessage) -> ChatMessage:
        if not message.id:
            message.id = new_message_id()
        if not message.timestamp:
            message.timestamp = _now_hhmm()
        with self._lock:
            self._store.setdefault(chat_id, []).append(message)
        return message

    def update(self, chat_id: str, message: ChatMessage) -> None:
        """按 id 原位替换消息（用于把 streaming 占位消息更新为最终内容）。"""
        with self._lock:
            msgs = self._store.get(chat_id, [])
            for i, existing in enumerate(msgs):
                if existing.id == message.id:
                    msgs[i] = message
                    return
        raise KeyError(f"message {message.id!r} not found in chat {chat_id!r}")

    def delete(self, chat_id: str, message_id: str) -> None:
        with self._lock:
            msgs = self._store.get(chat_id, [])
            self._store[chat_id] = [m for m in msgs if m.id != message_id]

    def clear(self, chat_id: str) -> None:
        with self._lock:
            self._store.pop(chat_id, None)
            self._summaries.pop(chat_id, None)

    # -- 上下文摘要 -----------------------------------------------------
    def load_context_summary(self, chat_id: str) -> dict | None:
        with self._lock:
            value = self._summaries.get(chat_id)
            return dict(value) if value else None

    def save_context_summary(
        self,
        chat_id: str,
        *,
        text: str,
        covered_message_id: str,
        covered_count: int,
    ) -> None:
        with self._lock:
            self._summaries[chat_id] = {
                "text": text,
                "covered_message_id": covered_message_id,
                "covered_count": int(covered_count),
            }

    def clear_context_summary(self, chat_id: str) -> None:
        with self._lock:
            self._summaries.pop(chat_id, None)
