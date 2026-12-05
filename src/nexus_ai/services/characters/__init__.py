"""角色档案服务（Agent 03）。

对外入口：``create_character_service()``。返回对象满足
``ui.viewmodels.interfaces.CharacterService`` 协议（runtime_checkable，
可用 ``isinstance`` 校验），语义与 ``MockCharacterService`` 一致。

存储策略
--------
* 显式传入 ``repository``：直接使用（须满足 ``CharacterRepository`` 协议）；
* 未传入：自动尝试接入 Agent 02 的 SQLite 存储（``nexus_ai.db.Database``），
  未就绪或接入失败时用内存仓库兜底（重启后数据不保留）；
* 首次启动若库为空，写入 4 个演示角色（与 Mock 同款）。
"""
from __future__ import annotations

import logging

from nexus_ai.core.models import Character

from .persona import (
    MEMORY_KIND_LABELS,
    PersonaCompiler,
    PersonaSpec,
    PromptContext,
    describe_relationship,
    estimate_tokens,
)
from .presets import preset_characters, preset_personas
from .repository import CharacterRepository, InMemoryCharacterRepository
from .service import CharacterServiceImpl, SLOW_CALL_MS

__all__ = [
    "CharacterRepository",
    "InMemoryCharacterRepository",
    "CharacterServiceImpl",
    "SLOW_CALL_MS",
    "preset_characters",
    "preset_personas",
    "create_character_service",
    "PersonaSpec",
    "PromptContext",
    "PersonaCompiler",
    "MEMORY_KIND_LABELS",
    "estimate_tokens",
    "describe_relationship",
]

logger = logging.getLogger(__name__)


def create_character_service(
    repository: CharacterRepository | None = None,
    *,
    seed: bool = True,
) -> CharacterServiceImpl:
    """创建角色档案服务。

    Args:
        repository: 可选的仓库实现；None 时自动尝试 SQLite，失败兜底内存仓库。
        seed: 是否在库为空时写入 4 个演示角色（默认开启）。

    Returns:
        满足 ``interfaces.CharacterService`` 协议的服务实例。
    """
    if repository is None:
        repository = _try_sqlite_repository()
    if repository is None:
        logger.info("SQLite 角色仓库不可用，使用内存仓库兜底（重启后数据不保留）")
        repository = InMemoryCharacterRepository()
    service = CharacterServiceImpl(repository)
    if seed:
        service.seed_if_empty(preset_characters())
    return service


class _SQLiteCharacterAdapter:
    """把 Agent 02 的 ``SQLiteCharacterRepository`` 适配到本服务的仓库协议。

    为什么需要适配层
    ----------------
    Agent 02 的持久层用 ``list()/save()`` 命名，本服务的 ``CharacterRepository``
    协议用 ``list_all()/put()/is_empty()``。两边各自合理，但直接对接会因
    方法名不一致而始终探测失败——实际后果是**角色数据一直在内存里，
    关掉软件就丢失**。适配层让两边都不必改动，也不影响各自的单元测试。

    本适配器只做转接，不做任何缓存或语义改变。
    """

    def __init__(self, repository: object) -> None:
        self._repo = repository

    def list_all(self) -> list[Character]:
        return list(self._repo.list())  # type: ignore[attr-defined]

    def get(self, character_id: str) -> Character | None:
        return self._repo.get(character_id)  # type: ignore[attr-defined]

    def put(self, character: Character) -> None:
        self._repo.save(character)  # type: ignore[attr-defined]

    def delete(self, character_id: str) -> None:
        self._repo.delete(character_id)  # type: ignore[attr-defined]

    def is_empty(self) -> bool:
        return not self.list_all()


def _try_sqlite_repository() -> CharacterRepository | None:
    """尝试构造 Agent 02 的 SQLite 仓库；未就绪 / 失败返回 None。

    两个必须显式处理的接线差异：

    1. ``Database(db_path)`` 是**必需位置参数**——不传会抛 ``TypeError``，
       此前这里调用 ``Database()`` 导致每次都静默回退内存仓库。
       路径统一由 ``core.config.get_app_paths()`` 解析，保证 ``NEXUS_AI_HOME``
       重定向对全部模块一致生效。
    2. 方法名不同（见 :class:`_SQLiteCharacterAdapter`）。
    """
    try:
        # 延迟导入：Agent 02 未就绪（无 nexus_ai.db）时静默兜底。
        from nexus_ai.db import Database
    except Exception:  # noqa: BLE001 - ImportError 及任何加载期异常都走兜底
        return None

    try:
        from nexus_ai.core.config import get_app_paths

        db_path = get_app_paths().db_path
    except Exception:  # noqa: BLE001 - 配置模块异常时无法安全定位库文件
        logger.warning("无法解析数据库路径，回退内存仓库", exc_info=True)
        return None

    try:
        db = Database(db_path)
    except Exception:  # noqa: BLE001
        logger.warning("nexus_ai.db.Database 构造失败，回退内存仓库", exc_info=True)
        return None

    repository = getattr(db, "characters", None)
    if repository is None:
        logger.warning("Database 未暴露 characters 仓库，回退内存仓库")
        return None

    # 已经是本服务协议形态（list_all/put）则直接使用，否则加适配层
    if all(hasattr(repository, name) for name in ("list_all", "put", "is_empty")):
        logger.info("已接入 SQLite 角色仓库：%s", type(repository).__name__)
        return repository  # type: ignore[return-value]

    if all(hasattr(repository, name) for name in ("list", "save", "delete")):
        logger.info(
            "已接入 SQLite 角色仓库：%s（经适配层，持久化生效）",
            type(repository).__name__,
        )
        return _SQLiteCharacterAdapter(repository)  # type: ignore[return-value]

    logger.warning("characters 仓库形态无法识别，回退内存仓库")
    return None
