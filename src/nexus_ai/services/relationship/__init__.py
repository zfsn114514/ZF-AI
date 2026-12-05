"""ZF AI 关系服务。

公共入口
--------
:func:`create_relationship_service`
    创建关系服务（``runtime.registry`` 按此约定名探测，**零参可调用**）。
:class:`RelationshipService`
    服务实现，可直接用自定义仓库构造（测试用）。
:func:`estimate_sentiment`
    轻量情感估计（纯函数，可独立使用与测试）。

接线
----
优先探测 Agent 02 的持久层（``nexus_ai.db.Database`` 的 ``relationships``
仓库，协议为 ``get/list_from/list_to/upsert/delete``），并通过
``core.config`` 解析数据库路径——不自行拼接 ``%APPDATA%``，保证
``NEXUS_AI_HOME`` 重定向对全部模块一致生效。

探测失败（模块未就绪、建表失败、仓库协议不符）时退回内存仓库，
功能可用但重启不保留，并在日志中明确标注。

依赖方向
--------
关系服务**不依赖聊天服务**：依赖方向是 chat → relationship（聊天结束后
把情感倾向交给关系服务），反向依赖会造成循环（架构 §4.2）。
"""
from __future__ import annotations

import logging
from typing import Any

from .sentiment import (
    INTENSIFIERS,
    NEGATIVE_WORDS,
    POSITIVE_WORDS,
    estimate_sentiment,
)
from .service import (
    AFFINITY_STEP,
    TRUST_STEP,
    InMemoryRelationshipRepository,
    RelationshipRepositoryLike,
    RelationshipService,
)
from .types import (
    CORE_RELATIONSHIP_READY,
    STAGES,
    STAGE_ORDER,
    USER_SENTINEL_ID,
    Relationship,
)

_logger = logging.getLogger(__name__)

__all__ = [
    "Relationship",
    "RelationshipService",
    "RelationshipRepositoryLike",
    "InMemoryRelationshipRepository",
    "STAGES",
    "STAGE_ORDER",
    "USER_SENTINEL_ID",
    "CORE_RELATIONSHIP_READY",
    "AFFINITY_STEP",
    "TRUST_STEP",
    "POSITIVE_WORDS",
    "NEGATIVE_WORDS",
    "INTENSIFIERS",
    "estimate_sentiment",
    "create_relationship_service",
]


def _resolve_db_path(override: Any) -> Any:
    """解析数据库路径：显式 override > core.config 解析结果 > None。"""
    if override is not None:
        return override
    try:
        from nexus_ai.core.config import get_app_paths  # noqa: PLC0415

        return get_app_paths().db_path
    except Exception:  # noqa: BLE001 - 配置模块未就绪时交由下方兜底
        _logger.debug("core.config 不可用，无法解析数据库路径", exc_info=True)
        return None


def _try_sqlite_service(db_path: Any) -> RelationshipService | None:
    """尝试用 SQLite 仓库构造关系服务；任何一步失败返回 None。"""
    try:
        from nexus_ai.db import Database  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        _logger.debug("nexus_ai.db 不可用，关系服务将使用内存仓库")
        return None

    resolved = _resolve_db_path(db_path)
    if resolved is None:
        _logger.debug("无法解析数据库路径，关系服务将使用内存仓库")
        return None

    try:
        db = Database(resolved)
    except Exception:  # noqa: BLE001 - 建表/迁移失败都退回内存
        _logger.warning(
            "Database(%s) 构造失败，关系服务回退内存仓库", resolved, exc_info=True
        )
        return None

    repository = getattr(db, "relationships", None)
    if repository is None:
        # 兼容另一种接线：Database 自身即关系仓库
        if all(
            hasattr(db, name)
            for name in ("get", "list_from", "list_to", "upsert", "delete")
        ):
            repository = db
        else:
            _logger.warning("Database 未暴露 relationships 仓库，关系服务回退内存仓库")
            return None

    if not all(
        hasattr(repository, name)
        for name in ("get", "list_from", "list_to", "upsert", "delete")
    ):
        _logger.warning("relationships 仓库不符合协议，关系服务回退内存仓库")
        return None

    _logger.info("关系服务：使用 SQLite 仓库（%s）", resolved)
    return RelationshipService(repository)


def create_relationship_service(
    *,
    db_path: Any = None,
    repository: RelationshipRepositoryLike | None = None,
    prefer_sqlite: bool = True,
) -> RelationshipService:
    """创建关系服务。

    :param db_path: 覆盖数据库路径（默认由 ``core.config.get_app_paths()`` 决定）。
    :param repository: 显式注入仓库（测试用，注入后跳过全部探测）。
    :param prefer_sqlite: False 时强制使用内存仓库。
    """
    if repository is not None:
        return RelationshipService(repository)

    if prefer_sqlite:
        service = _try_sqlite_service(db_path)
        if service is not None:
            return service

    _logger.info("关系服务：使用内存仓库兜底（重启后数据不保留）")
    return RelationshipService(InMemoryRelationshipRepository())

