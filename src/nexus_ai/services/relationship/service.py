"""RelationshipService：关系状态的读取与演化。

关系是**有方向的**（ADR-04）：``from_character_id`` 对 ``to_character_id`` 的
态度由 ``affinity`` / ``trust`` / ``stage`` 描述，A→B 与 B→A 完全独立。

数值规则（实现与本任务书一致，测试逐条断言）
--------------------------------------------
每次互动后：

* ``affinity += sentiment * 0.05 * weight``，钳制到 [-1, 1]
* ``trust += (sentiment * 0.5 + 0.5 - trust) * 0.02 * weight``，钳制到 [0, 1]
* 阶段由 affinity 与 trust 决定::

      affinity >= 0.8 且 trust >= 0.7  -> intimate
      affinity >= 0.5                 -> close
      affinity >= 0.2                 -> friend
      affinity >= -0.1                -> acquaintance
      否则                            -> stranger

* **阶段只升不降**：只有当 ``affinity < -0.3``（真的闹翻了）才回落一档，
  避免一次口角就把多年交情清零。

关于"互动次数"
--------------
``core.models.Relationship`` 带 ``interactions`` 计数（v3 schema 已有
``interactions`` 列），每次互动累加 1。但阶段推导**以 affinity/trust 阈值
规则为准**——给出的阈值规则中并未出现次数项，次数只作记录，不参与判定。
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Protocol

from .sentiment import estimate_sentiment
from .types import (
    STAGES,
    USER_SENTINEL_ID,
    Relationship,
    stage_index,
    with_changes,
)

__all__ = [
    "RelationshipService",
    "RelationshipRepositoryLike",
    "InMemoryRelationshipRepository",
    "AFFINITY_STEP",
    "TRUST_STEP",
]

_logger = logging.getLogger(__name__)

#: 每次互动的亲和度增量系数
AFFINITY_STEP = 0.05
#: 每次互动的信任度收敛系数
TRUST_STEP = 0.02
#: affinity 低于该值时允许回落一档
FALLBACK_AFFINITY = -0.3
#: 情感倾向低于该值视为「敌意互动」，触发阶段回落一档
HOSTILE_SENTIMENT = -0.3


def _now_iso() -> str:
    """当前时间（ISO8601 UTC），与持久层的时间格式一致。"""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class RelationshipRepositoryLike(Protocol):
    """本服务对仓库的最小依赖（与 Agent 02 的 ``RelationshipRepository`` 同形）。

    方法名与 Agent 02 任务书中的协议一致：``get`` / ``list_from`` / ``list_to`` /
    ``upsert`` / ``delete``。
    """

    def get(self, from_character_id: str, to_character_id: str) -> Relationship | None: ...

    def list_from(self, character_id: str) -> list[Relationship]: ...

    def list_to(self, character_id: str) -> list[Relationship]: ...

    def upsert(self, rel: Relationship) -> Relationship: ...

    def delete(self, relationship_id: str) -> None: ...


class InMemoryRelationshipRepository:
    """内存兜底仓库：进程内存储，线程安全（重启后不保留）。"""

    def __init__(self) -> None:
        self._rows: dict[str, Relationship] = {}
        self._lock = threading.RLock()

    def get(self, from_character_id: str, to_character_id: str) -> Relationship | None:
        with self._lock:
            for row in self._rows.values():
                if (
                    row.from_character_id == from_character_id
                    and row.to_character_id == to_character_id
                ):
                    return row
            return None

    def list_from(self, character_id: str) -> list[Relationship]:
        with self._lock:
            return [row for row in self._rows.values() if row.from_character_id == character_id]

    def list_to(self, character_id: str) -> list[Relationship]:
        with self._lock:
            return [row for row in self._rows.values() if row.to_character_id == character_id]

    def upsert(self, rel: Relationship) -> Relationship:
        with self._lock:
            self._rows[rel.id] = rel
            return rel

    def delete(self, relationship_id: str) -> None:
        with self._lock:
            self._rows.pop(relationship_id, None)


class RelationshipService:
    """关系服务：读取关系、记录互动、演化亲密度与阶段。

    :param repository: 满足 :class:`RelationshipRepositoryLike` 的仓库；
        缺省使用内存仓库（工厂在持久层就绪后注入 SQLite 实现）。
    """

    def __init__(self, repository: RelationshipRepositoryLike | None = None) -> None:
        self._repo: RelationshipRepositoryLike = repository or InMemoryRelationshipRepository()
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def get(self, from_character_id: str, to_character_id: str) -> Relationship:
        """读取 A→B 的关系。

        尚不存在时返回一个**默认关系**（好感 0、信任 0.5、阶段 stranger），
        便于调用方直接读取而无需判空；默认关系不会落库。
        """
        found = self._repo.get(from_character_id, to_character_id)
        if found is not None:
            return found
        return self._new_relationship(from_character_id, to_character_id)

    def list_for(self, character_id: str) -> list[Relationship]:
        """列出与该角色有关的所有关系（出向 + 入向）。

        关系是有方向的，因此"与 X 有关的关系"包含 X→他人 与 他人→X 两侧；
        按 id 去重（同一对只保留一条）。``character_id`` 传 ``"__user__"``
        时得到所有角色对用户的关系。
        """
        rows = list(self._repo.list_from(character_id)) + list(
            self._repo.list_to(character_id)
        )
        seen: set[str] = set()
        unique: list[Relationship] = []
        for row in rows:
            key = row.id or f"{row.from_character_id}->{row.to_character_id}"
            if key in seen:
                continue
            seen.add(key)
            unique.append(row)
        unique.sort(key=lambda r: (r.from_character_id, r.to_character_id))
        return unique

    def get_with_user(self, character_id: str) -> Relationship:
        """便捷方法：读取角色对用户（``"__user__"``）的关系。"""
        return self.get(character_id, USER_SENTINEL_ID)

    # ------------------------------------------------------------------
    # 演化
    # ------------------------------------------------------------------
    def apply_interaction(
        self,
        from_character_id: str,
        to_character_id: str,
        *,
        sentiment: float,
        weight: float = 1.0,
    ) -> Relationship:
        """一次互动后更新关系并返回最新状态。

        :param from_character_id: 关系的持有方（通常是角色）。
        :param to_character_id: 关系的对象方（角色或 ``"__user__"``）。
        :param sentiment: 情感倾向，取值 [-1, 1]（由 :func:`estimate_sentiment` 给出）。
        :param weight: 权重，默认 1.0；0 表示不产生变化。
        :return: 更新后的关系（已落库）。
        """
        value = _clamp(float(sentiment), -1.0, 1.0)
        factor = max(0.0, float(weight))

        with self._lock:
            existing = self._repo.get(from_character_id, to_character_id)
            if existing is None:
                existing = self._new_relationship(from_character_id, to_character_id)

            affinity = _clamp(
                float(existing.affinity) + value * AFFINITY_STEP * factor, -1.0, 1.0
            )
            trust = _clamp(
                float(existing.trust)
                + (value * 0.5 + 0.5 - float(existing.trust)) * TRUST_STEP * factor,
                0.0,
                1.0,
            )
            target_stage = self._derive_stage(affinity, trust)
            hostile = factor > 0 and value <= HOSTILE_SENTIMENT
            stage = self._next_stage(
                existing.stage, target_stage, affinity, hostile=hostile
            )

            now = _now_iso()
            updated = with_changes(
                existing,
                affinity=round(affinity, 6),
                trust=round(trust, 6),
                stage=stage,
                interactions=int(existing.interactions or 0) + 1,
                last_interaction=now,
            )
            return self._repo.upsert(updated)

    def estimate_sentiment(self, text: str) -> float:
        """轻量情感估计（离线、确定性），返回 [-1, 1]。"""
        return estimate_sentiment(text)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    @staticmethod
    def _new_relationship(from_character_id: str, to_character_id: str) -> Relationship:
        """构造一条默认关系（未落库）。"""
        return Relationship(
            id=uuid.uuid4().hex,
            from_character_id=from_character_id,
            to_character_id=to_character_id,
            affinity=0.0,
            trust=0.5,
            stage="stranger",
            interactions=0,
            last_interaction="",
            note="",
        )

    @staticmethod
    def _derive_stage(affinity: float, trust: float) -> str:
        """由好感与信任推导目标阶段。"""
        if affinity >= 0.8 and trust >= 0.7:
            return "intimate"
        if affinity >= 0.5:
            return "close"
        if affinity >= 0.2:
            return "friend"
        if affinity >= -0.1:
            return "acquaintance"
        return "stranger"

    @staticmethod
    def _next_stage(
        current: str,
        target: str,
        affinity: float,
        hostile: bool = False,
    ) -> str:
        """阶段迁移：只升不降；敌意互动或 affinity < -0.3 时回落一档。

        回落**最多一档**——一次吵架不应把多年交情直接清成陌生人。
        """
        current_index = stage_index(current)
        target_index = stage_index(target)
        if hostile or affinity < FALLBACK_AFFINITY:
            return STAGES[max(0, current_index - 1)]
        if target_index >= current_index:
            return target
        return current
