"""适配层：把持久层仓储适配成各业务服务期望的仓库协议。

为什么需要这一层
----------------
业务层与持久层由不同 Agent 交付，双方的仓库**方法名不同但语义相同**
（这是 V0.1 角色从不落库、聊天记录不落库的直接原因）：

======================  ==========================  ==============================
业务协议                 持久层实现                  差异
======================  ==========================  ==============================
``ChatRepository``       ``SQLiteMessageRepository``  ``get_history/update/delete/clear``
                                                    vs ``list_by_character/delete_for_character``
``CharacterRepository``  ``SQLiteCharacterRepository`` ``list_all/put`` vs ``list/save``
``ProviderRepository``   ``SQLiteProviderRepository``  ``list_all/delete→bool`` vs ``list/delete``
======================  ==========================  ==============================

适配层只做**协议翻译**（方法名映射 + 数据类互转），不含任何业务逻辑，
也不修改 ``services/**`` 与 ``db/**`` 的任何文件——这正是集成层的职责。
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import replace
from typing import Any, Callable

logger = logging.getLogger("nexus_ai.runtime")

__all__ = [
    "SqliteChatRepositoryAdapter",
    "SqliteCharacterRepositoryAdapter",
    "SqliteProviderRepositoryAdapter",
    "make_memory_aware_character_provider",
]


# ---------------------------------------------------------------------------
# 消息数据类互转：持久层用 core.models，UI/服务层用 ui.viewmodels.interfaces
# ---------------------------------------------------------------------------

def _to_ui_message(message: Any) -> Any:
    """持久层 ChatMessage → UI 层 ChatMessage（结构相同，逐字段拷贝）。"""
    from nexus_ai.ui.viewmodels.interfaces import ChatMessage as UiChatMessage

    return UiChatMessage(
        id=message.id,
        role=message.role,
        content=message.content,
        streaming=bool(getattr(message, "streaming", False)),
        timestamp=getattr(message, "timestamp", "") or "",
        error=getattr(message, "error", "") or "",
        attachments=list(getattr(message, "attachments", None) or []),
        thinking=str(getattr(message, "thinking", "") or ""),
    )


def _to_core_message(message: Any) -> Any:
    """UI 层 ChatMessage → 持久层 ChatMessage。"""
    from nexus_ai.core.models import ChatMessage as CoreChatMessage

    return CoreChatMessage(
        id=message.id,
        role=message.role,
        content=message.content,
        streaming=bool(getattr(message, "streaming", False)),
        timestamp=getattr(message, "timestamp", "") or "",
        error=getattr(message, "error", "") or "",
        attachments=list(getattr(message, "attachments", None) or []),
        thinking=str(getattr(message, "thinking", "") or ""),
    )


def _message_metadata(message: Any) -> str:
    """与持久层 ``_message_metadata`` 同构的 metadata JSON（更新时复用）。"""
    metadata: dict[str, object] = {}
    if getattr(message, "streaming", False):
        metadata["streaming"] = True
    timestamp = getattr(message, "timestamp", "") or ""
    if timestamp:
        metadata["display_ts"] = timestamp
    error = getattr(message, "error", "") or ""
    if error:
        metadata["error"] = error
    return json.dumps(metadata, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 聊天仓储适配
# ---------------------------------------------------------------------------

class SqliteChatRepositoryAdapter:
    """把 ``db.messages`` 适配成 ``nexus_ai.services.chat.repository.ChatRepository``。

    ``update`` / ``delete`` 需要按 ``message_id`` 精确操作，持久层仓库只提供
    整角色清理，因此这两个方法通过 ``Database.connections``（公开的连接管理器）
    执行 SQL——不改动持久层源码。
    """

    def __init__(self, repository: Any, connections: Any = None) -> None:
        self._repo = repository
        self._conn = connections
        self._degraded = False
        self._summary_ready = False
        self._summary_cache: dict[str, dict] = {}

    # -- ChatRepository 协议 -------------------------------------------
    def get_history(self, chat_id: str) -> list[Any]:
        rows = self._repo.list_by_character(chat_id, limit=1000, offset=0)
        return [_to_ui_message(row) for row in rows]

    def append(self, chat_id: str, message: Any) -> Any:
        stored = self._repo.append(chat_id, _to_core_message(message))
        return _to_ui_message(stored)

    def update(self, chat_id: str, message: Any) -> None:
        """更新已落库消息的内容（流式结束后把最终回复写回）。"""
        if self._conn is None:
            self._warn_degraded("update")
            return
        try:
            with self._conn.write() as conn:
                conn.execute(
                    "UPDATE chat_messages SET content = ?, metadata_json = ? "
                    "WHERE id = ? AND character_id = ?",
                    (
                        message.content,
                        _message_metadata(message),
                        message.id,
                        chat_id,
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - 落库失败不应中断对话
            logger.warning("聊天消息更新落库失败（%s: %s）", type(exc).__name__, exc)

    def delete(self, chat_id: str, message_id: str) -> None:
        """删除单条消息（生成出错时清理 assistant 占位）。"""
        if self._conn is None:
            self._warn_degraded("delete")
            return
        try:
            with self._conn.write() as conn:
                conn.execute(
                    "DELETE FROM chat_messages WHERE id = ? AND character_id = ?",
                    (message_id, chat_id),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("聊天消息删除落库失败（%s: %s）", type(exc).__name__, exc)

    def clear(self, chat_id: str) -> None:
        """清空某角色的全部消息（连同上下文摘要一起清掉）。"""
        self._repo.delete_for_character(chat_id)
        self.clear_context_summary(chat_id)

    # -- 上下文摘要 -----------------------------------------------------
    def _ensure_summary_table(self) -> bool:
        if self._conn is None:
            return False
        if self._summary_ready:
            return True
        try:
            with self._conn.write() as conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS chat_context_summaries ("
                    " character_id TEXT PRIMARY KEY,"
                    " summary TEXT NOT NULL DEFAULT '',"
                    " covered_message_id TEXT NOT NULL DEFAULT '',"
                    " covered_count INTEGER NOT NULL DEFAULT 0,"
                    " updated_at TEXT NOT NULL DEFAULT ''"
                    ")"
                )
            self._summary_ready = True
            return True
        except Exception as exc:  # noqa: BLE001 - 摘要落库失败只降级，不影响聊天
            logger.warning("创建上下文摘要表失败（%s: %s）", type(exc).__name__, exc)
            return False

    def load_context_summary(self, chat_id: str) -> dict | None:
        if self._ensure_summary_table():
            try:
                with self._conn.read() as conn:
                    row = conn.execute(
                        "SELECT summary, covered_message_id, covered_count "
                        "FROM chat_context_summaries WHERE character_id = ?",
                        (chat_id,),
                    ).fetchone()
                if row is not None:
                    return {
                        "text": str(row[0] or ""),
                        "covered_message_id": str(row[1] or ""),
                        "covered_count": int(row[2] or 0),
                    }
            except Exception as exc:  # noqa: BLE001
                logger.warning("读取上下文摘要失败（%s: %s）", type(exc).__name__, exc)
        value = self._summary_cache.get(chat_id)
        return dict(value) if value else None

    def save_context_summary(
        self,
        chat_id: str,
        *,
        text: str,
        covered_message_id: str,
        covered_count: int,
    ) -> None:
        payload = {
            "text": text,
            "covered_message_id": covered_message_id,
            "covered_count": int(covered_count),
        }
        self._summary_cache[chat_id] = payload
        if not self._ensure_summary_table():
            return
        try:
            with self._conn.write() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO chat_context_summaries"
                    " (character_id, summary, covered_message_id, covered_count, updated_at)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (
                        chat_id,
                        text,
                        covered_message_id,
                        int(covered_count),
                        time.strftime("%Y-%m-%dT%H:%M:%S"),
                    ),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("保存上下文摘要失败（%s: %s）", type(exc).__name__, exc)

    def clear_context_summary(self, chat_id: str) -> None:
        self._summary_cache.pop(chat_id, None)
        if not self._ensure_summary_table():
            return
        try:
            with self._conn.write() as conn:
                conn.execute(
                    "DELETE FROM chat_context_summaries WHERE character_id = ?",
                    (chat_id,),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("清除上下文摘要失败（%s: %s）", type(exc).__name__, exc)

    # -- 内部 ------------------------------------------------------------
    def _warn_degraded(self, operation: str) -> None:
        if not self._degraded:
            self._degraded = True
            logger.warning(
                "聊天仓储适配器缺少连接管理器，%s 操作不会落库（数据将不持久）", operation
            )


# ---------------------------------------------------------------------------
# 角色仓储适配
# ---------------------------------------------------------------------------

class SqliteCharacterRepositoryAdapter:
    """把 ``db.characters`` 适配成 ``services.characters.repository.CharacterRepository``。"""

    def __init__(self, repository: Any) -> None:
        self._repo = repository

    def list_all(self) -> list[Any]:
        return list(self._repo.list())

    def get(self, character_id: str) -> Any | None:
        return self._repo.get(character_id)

    def put(self, character: Any) -> None:
        self._repo.save(character)

    def delete(self, character_id: str) -> None:
        self._repo.delete(character_id)

    def is_empty(self) -> bool:
        return not self.list_all()


# ---------------------------------------------------------------------------
# Provider 仓储适配
# ---------------------------------------------------------------------------

class SqliteProviderRepositoryAdapter:
    """把 ``db.providers`` 适配成 ``services.providers.repository.ProviderRepository``。"""

    def __init__(self, repository: Any) -> None:
        self._repo = repository

    def list_all(self) -> list[Any]:
        return list(self._repo.list())

    def get(self, provider_id: str) -> Any | None:
        return self._repo.get(provider_id)

    def save(self, config: Any) -> Any:
        return self._repo.save(config)

    def delete(self, provider_id: str) -> bool:
        """持久层 delete 无返回值；按「删除前是否存在」返回布尔。"""
        existed = self._repo.get(provider_id) is not None
        self._repo.delete(provider_id)
        return existed


# ---------------------------------------------------------------------------
# 记忆 → prompt
# ---------------------------------------------------------------------------

def make_memory_aware_character_provider(
    character_service: Any,
    memory_service: Any = None,
    *,
    max_memories: int = 8,
) -> Callable[[str], Any | None]:
    """构造「带记忆的角色提供器」，供聊天服务组装 System Prompt。

    聊天服务通过 ``character_provider(character_id)`` 取角色档案再交给
    ``build_chat_payload_messages`` 组装 prompt；这里把该角色的长期记忆
    以「【长期记忆】」段落追加到 persona 中——**记忆因此进入 prompt**，
    而不必修改聊天服务（Agent 04 的文件）。

    Args:
        character_service: 满足 ``CharacterService`` 协议的服务实例。
        memory_service: 满足 ``MemoryService`` 协议的服务实例；None 时只返回原角色。
        max_memories: 注入 prompt 的记忆条数上限（按重要性倒序）。

    Returns:
        ``character_provider(character_id) -> Character | None``
    """

    def _provider(character_id: str) -> Any | None:
        if character_service is None:
            return None
        getter = getattr(character_service, "get_character", None)
        if not callable(getter):
            return None
        character = getter(character_id)
        if character is None:
            return None
        if memory_service is None:
            return character
        lister = getattr(memory_service, "list_memories", None)
        if not callable(lister):
            return character
        try:
            memories = list(lister(character_id) or [])
        except Exception as exc:  # noqa: BLE001 - 记忆读取失败不影响对话
            logger.warning(
                "读取角色 %s 的记忆失败（%s: %s）", character_id, type(exc).__name__, exc
            )
            return character
        if not memories:
            return character
        lines = []
        for memory in memories[:max_memories]:
            content = getattr(memory, "content", "") or ""
            if content:
                lines.append(f"- {content}")
        if not lines:
            return character
        persona = getattr(character, "persona", "") or ""
        block = "【长期记忆】\n" + "\n".join(lines)
        try:
            return replace(character, persona=f"{persona}\n\n{block}".strip())
        except Exception as exc:  # noqa: BLE001 - 非 dataclass 角色则原样返回
            logger.debug(
                "角色 %s 不支持 dataclasses.replace，原样返回（%s）", character_id, exc
            )
            return character

    return _provider
