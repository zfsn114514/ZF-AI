"""MemoryServiceImpl：长期记忆的增删改查与对话提取。

实现 ``nexus_ai.ui.viewmodels.interfaces.MemoryService`` 协议，并额外提供
若干不破坏 ``runtime_checkable`` 校验的扩展方法。

线程模型
--------
全部方法同步立即返回。底层 SQLite 走每线程独立连接（见
``nexus_ai.db.connection``），因此可以从 UI 线程、Provider 回调线程
任意调用，无需额外加锁——本类自身不加全局锁，只在内存缓存上做
读-改-写时使用实例锁。

缓存策略
--------
``list_memories`` 的结果按 ``(character_id, kind)`` 缓存，任何写操作
（add/update/delete）使该角色的全部缓存失效。记忆总量通常 < 数百条，
全量失效的成本可以忽略，换来的是永不过期的正确性。
"""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import replace
from typing import Callable, Protocol

from nexus_ai.core.models import Memory

from .extract import Candidate, extract_candidates

_logger = logging.getLogger(__name__)

__all__ = ["MemoryRepositoryLike", "MemoryServiceImpl", "InMemoryMemoryRepository"]

#: 记忆类型合法取值（与 schema 的 CHECK 约束保持一致）
VALID_KINDS: tuple[str, ...] = ("fact", "preference", "event", "relationship")


class MemoryRepositoryLike(Protocol):
    """本服务对仓库的最小依赖（SQLite 与内存实现都满足）。"""

    def list(self, character_id: str, kind: str | None = None) -> list[Memory]: ...
    def get(self, memory_id: str) -> Memory | None: ...
    def add(self, memory: Memory) -> Memory: ...
    def update(self, memory_id: str, changes: dict) -> Memory | None: ...
    def delete(self, memory_id: str) -> None: ...
    def count(self, character_id: str) -> int: ...
    def count_by_kind(self, character_id: str) -> dict[str, int]: ...


class InMemoryMemoryRepository:
    """内存兜底仓库：SQLite 不可用时保证功能不中断（重启丢失）。"""

    def __init__(self) -> None:
        self._rows: dict[str, Memory] = {}
        self._order: list[str] = []
        self._lock = threading.RLock()

    def list(self, character_id: str, kind: str | None = None) -> list[Memory]:
        with self._lock:
            rows = [
                self._rows[mid] for mid in self._order
                if mid in self._rows and self._rows[mid].character_id == character_id
            ]
        if kind is not None:
            rows = [row for row in rows if row.kind == kind]
        rows.sort(key=lambda m: (-m.importance, m.created_at), reverse=False)
        return rows

    def get(self, memory_id: str) -> Memory | None:
        with self._lock:
            return self._rows.get(memory_id)

    def add(self, memory: Memory) -> Memory:
        with self._lock:
            self._rows[memory.id] = memory
            if memory.id not in self._order:
                self._order.append(memory.id)
        return memory

    def update(self, memory_id: str, changes: dict) -> Memory | None:
        with self._lock:
            row = self._rows.get(memory_id)
            if row is None:
                return None
            for key, value in changes.items():
                if hasattr(row, key):
                    setattr(row, key, value)
            return row

    def delete(self, memory_id: str) -> None:
        with self._lock:
            self._rows.pop(memory_id, None)
            if memory_id in self._order:
                self._order.remove(memory_id)

    def count(self, character_id: str) -> int:
        return len(self.list(character_id))

    def count_by_kind(self, character_id: str) -> dict[str, int]:
        result: dict[str, int] = {}
        for row in self.list(character_id):
            result[row.kind] = result.get(row.kind, 0) + 1
        return result


class MemoryServiceImpl:
    """长期记忆服务。

    :param repository: 满足 :class:`MemoryRepositoryLike` 的仓库。
    :param message_source: 返回某角色历史消息的可调用对象，供
        ``extract_candidates`` 使用。元素须为 ``(role, content)`` 二元组
        或带 ``role``/``content`` 属性的对象。为 None 时提取功能返回空列表
        （UI 会据此隐藏「从对话提取」按钮）。
    """

    def __init__(
        self,
        repository: MemoryRepositoryLike,
        message_source: Callable[[str], list] | None = None,
    ) -> None:
        self._repo = repository
        self._message_source = message_source
        self._lock = threading.RLock()
        self._cache: dict[tuple[str, str | None], list[Memory]] = {}

    # ------------------------------------------------------------------
    # 协议方法
    # ------------------------------------------------------------------
    def list_memories(
        self, character_id: str, kind: str | None = None
    ) -> list[Memory]:
        """列出某角色的有效记忆（按重要性倒序）。"""
        if kind is not None and kind not in VALID_KINDS:
            raise ValueError(f"未知的记忆类型：{kind!r}（合法值：{VALID_KINDS}）")
        key = (character_id, kind)
        with self._lock:
            cached = self._cache.get(key)
        if cached is not None:
            return list(cached)
        rows = self._repo.list(character_id, kind)
        with self._lock:
            self._cache[key] = rows
        return list(rows)

    def add_memory(
        self,
        character_id: str,
        content: str,
        kind: str = "fact",
        importance: float = 0.5,
    ) -> Memory:
        """新增记忆。content 为空串或全空白抛 ValueError。"""
        text = (content or "").strip()
        if not text:
            raise ValueError("记忆内容不能为空")
        if kind not in VALID_KINDS:
            raise ValueError(f"未知的记忆类型：{kind!r}（合法值：{VALID_KINDS}）")
        memory = Memory(
            # id 由服务层分配：内存仓库以 id 为字典键，若留空串则多条记录
            # 会互相覆盖（SQLite 仓储虽会补生成，但不能依赖仓库实现差异）。
            id=uuid.uuid4().hex,
            character_id=character_id,
            content=text,
            kind=kind,
            importance=_clamp_importance(importance),
            source="manual",
        )
        saved = self._repo.add(memory)
        self._invalidate(character_id)
        return saved

    def update_memory(
        self,
        memory_id: str,
        content: str | None = None,
        kind: str | None = None,
        importance: float | None = None,
    ) -> Memory:
        """编辑记忆。只更新显式传入的字段；不存在抛 KeyError。"""
        changes: dict[str, object] = {}
        if content is not None:
            text = content.strip()
            if not text:
                raise ValueError("记忆内容不能为空")
            changes["content"] = text
        if kind is not None:
            if kind not in VALID_KINDS:
                raise ValueError(f"未知的记忆类型：{kind!r}（合法值：{VALID_KINDS}）")
            changes["kind"] = kind
        if importance is not None:
            changes["importance"] = _clamp_importance(importance)

        existing = self._repo.get(memory_id)
        if existing is None:
            raise KeyError(f"记忆不存在或已删除：{memory_id}")

        updated = self._repo.update(memory_id, changes) if changes else existing
        if updated is None:  # 并发删除
            raise KeyError(f"记忆不存在或已删除：{memory_id}")
        self._invalidate(existing.character_id)
        return updated

    def delete_memory(self, memory_id: str) -> None:
        """软删除记忆；不存在抛 KeyError。"""
        existing = self._repo.get(memory_id)
        if existing is None:
            raise KeyError(f"记忆不存在或已删除：{memory_id}")
        self._repo.delete(memory_id)
        self._invalidate(existing.character_id)

    def extract_candidates(
        self, character_id: str, limit: int = 20
    ) -> list[Memory]:
        """从历史对话提炼候选记忆（**未入库**，``id`` 为空串）。

        返回的对象只填充了 content / kind / importance / character_id，
        调用方确认后应逐条 ``add_memory`` 入库。
        """
        if self._message_source is None:
            return []
        try:
            messages = self._message_source(character_id)
        except Exception:  # noqa: BLE001 - 读取历史失败不应影响页面
            _logger.exception("读取角色 %s 的历史消息失败，跳过记忆提取", character_id)
            return []

        rows = self.list_memories(character_id)
        known = {(r.source_message_id, r.source_offset) for r in rows
                 if r.source_message_id and r.source_offset is not None}
        candidates: list[Candidate] = extract_candidates(
            messages, [r.content for r in rows], limit=limit, known_locations=known
        )
        return [
            Memory(
                id="",
                character_id=character_id,
                content=item.content,
                kind=item.kind,
                importance=item.importance,
                source="extracted",
                source_message_id=item.source_message_id,
                source_offset=item.source_offset if item.source_message_id else None,
            )
            for item in candidates
        ]

    def get_stats(self, character_id: str) -> dict:
        """记忆概况：总数、按类型分布、平均重要性。"""
        rows = self.list_memories(character_id)
        total = len(rows)
        by_kind = self._repo.count_by_kind(character_id)
        avg = round(sum(row.importance for row in rows) / total, 3) if total else 0.0
        return {"total": total, "by_kind": by_kind, "avg_importance": avg}

    # ------------------------------------------------------------------
    # 扩展能力（不参与协议校验）
    # ------------------------------------------------------------------
    def search(self, character_id: str, keyword: str) -> list[Memory]:
        """在当前角色的记忆里做子串搜索（大小写不敏感由 SQLite LIKE 决定）。"""
        keyword = (keyword or "").strip()
        if not keyword:
            return self.list_memories(character_id)
        rows = self.list_memories(character_id)
        lowered = keyword.lower()
        return [row for row in rows if lowered in row.content.lower()]

    def remember_many(
        self, character_id: str, candidates: list[Memory]
    ) -> list[Memory]:
        """批量入库候选记忆（跳过空内容与重复内容）。"""
        saved: list[Memory] = []
        existing = [row.content for row in self.list_memories(character_id)]
        from .extract import similarity

        for item in candidates:
            text = (item.content or "").strip()
            if item.character_id != character_id or item.kind not in VALID_KINDS:
                continue
            if not text or any(similarity(text, old) >= 0.95 for old in existing):
                continue
            saved.append(self._repo.add(replace(item, id=uuid.uuid4().hex, content=text,
                                                importance=_clamp_importance(item.importance))))
            self._invalidate(character_id)
            existing.append(text)
        return saved

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def source_utterance(self, memory: Memory) -> tuple[str, str] | None:
        lookup = getattr(self._repo, "source_utterance", None)
        return lookup(memory) if callable(lookup) else None

    def _invalidate(self, character_id: str) -> None:
        with self._lock:
            for key in [k for k in self._cache if k[0] == character_id]:
                self._cache.pop(key, None)


def _clamp_importance(value: float) -> float:
    """重要性钳制到 [0.0, 1.0]，NaN 视为 0.5。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.5
    if number != number:  # NaN
        return 0.5
    return max(0.0, min(1.0, round(number, 3)))
