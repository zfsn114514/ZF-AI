"""关系数据契约。

关系是**有方向的**：A 对 B 的态度 ≠ B 对 A 的态度（ADR-04）。
``to_character_id`` 允许指向用户——用固定哨兵 id ``"__user__"`` 表示
（Agent 02 的 v3 schema 对该列不建外键）。

``Relationship`` 优先从 ``nexus_ai.core.models`` 导入（共享数据源），
尚未就绪时在本模块提供同构的本地定义，保证本包可独立运行与测试。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

__all__ = [
    "Relationship",
    "STAGES",
    "STAGE_ORDER",
    "USER_SENTINEL_ID",
    "CORE_RELATIONSHIP_READY",
]

#: 关系阶段（由疏到亲），顺序即升降顺序
STAGES: tuple[str, ...] = ("stranger", "acquaintance", "friend", "close", "intimate")

#: 阶段索引（升序）
STAGE_ORDER: dict[str, int] = {stage: index for index, stage in enumerate(STAGES)}

#: 用户哨兵 id：关系指向"用户"而非角色时使用
USER_SENTINEL_ID = "__user__"

try:  # 共享数据源（Agent 01）就绪时优先使用
    from nexus_ai.core.models import Relationship  # type: ignore[attr-defined]

    CORE_RELATIONSHIP_READY = True
except ImportError:  # pragma: no cover - 共享类型尚未就绪时的本地回退

    @dataclass
    class Relationship:  # type: ignore[no-redef]
        """角色之间的关系状态（与 core.models.Relationship 同构）。"""

        id: str
        from_character_id: str
        to_character_id: str
        affinity: float = 0.0
        """好感度：-1 厌恶 ~ +1 亲密。"""
        trust: float = 0.5
        """信任度：0 提防 ~ 1 完全信任。"""
        stage: str = "stranger"
        """关系阶段：stranger/acquaintance/friend/close/intimate。"""
        last_interaction: str = ""
        created_at: str = ""
        updated_at: str = ""

    CORE_RELATIONSHIP_READY = False


def stage_index(stage: str) -> int:
    """返回阶段序号；未知阶段视为 stranger（0）。"""
    return STAGE_ORDER.get(stage, 0)


def with_changes(relationship: Any, **changes: Any) -> Any:
    """返回带字段变更的副本（兼容 dataclass 与任意对象）。"""
    if hasattr(relationship, "__dataclass_fields__"):
        return replace(relationship, **changes)
    new = copy_attributes(relationship)
    for key, value in changes.items():
        setattr(new, key, value)
    return new


def copy_attributes(relationship: Any) -> Any:
    """浅拷贝关系对象（避免直接改动仓库里共享的实例）。"""
    if hasattr(relationship, "__dataclass_fields__"):
        return replace(relationship)
    clone = type(relationship).__new__(type(relationship))
    clone.__dict__.update(getattr(relationship, "__dict__", {}))
    return clone
