"""Provider/模型管理服务。

模块一览
--------
* ``client``：独立可导入的 HTTP 探活客户端（Agent 04 聊天引擎可直接复用，
  不依赖 service 状态）。
* ``repository``：Provider 配置与「角色→模型绑定」的仓储抽象 + 内存兜底 +
  SQLite 适配器。
* ``service``：``ProviderServiceImpl``——实现 UI 契约中的 ``ProviderService`` 协议。
* ``router``：``ModelRouter``——按角色解析应使用的 Provider 与模型。
* ``resource``：``ModelResourceManager``——租约、并发限额、优先级排队与
  "请求式"卸载（**绝不**终止外部进程，ADR-07）。

对外入口：``create_provider_service()``（零参工厂，供 ``runtime.registry``
与 ``bootstrap`` 探测）。
"""

from __future__ import annotations

import logging

from .client import (
    ProbeResult,
    ProviderProbeError,
    normalize_base_url,
    probe_ollama,
    probe_openai_compatible,
    probe_provider,
)
from .repository import (
    InMemoryModelBindingRepository,
    InMemoryProviderRepository,
    ModelBinding,
    ModelBindingRepository,
    ProviderRepository,
    SQLiteModelBindingRepository,
    SQLiteProviderRepositoryAdapter,
)
from .resource import (
    Lease,
    ModelResourceManager,
    ProviderCapabilities,
    ResourceBusyError,
    UnloadOutcome,
)
from .router import ModelRouter, ResolvedModel
from .service import ProviderServiceImpl

__all__ = [
    # client
    "ProbeResult",
    "ProviderProbeError",
    "normalize_base_url",
    "probe_provider",
    "probe_openai_compatible",
    "probe_ollama",
    # repository
    "ProviderRepository",
    "InMemoryProviderRepository",
    "SQLiteProviderRepositoryAdapter",
    "ModelBinding",
    "ModelBindingRepository",
    "InMemoryModelBindingRepository",
    "SQLiteModelBindingRepository",
    # service
    "ProviderServiceImpl",
    # router
    "ModelRouter",
    "ResolvedModel",
    # resource
    "ModelResourceManager",
    "Lease",
    "ProviderCapabilities",
    "ResourceBusyError",
    "UnloadOutcome",
    # factories
    "create_provider_service",
    "create_model_router",
    "create_model_resource_manager",
]

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 工厂函数（runtime.registry 按约定名探测）
# ---------------------------------------------------------------------------


def create_provider_service() -> ProviderServiceImpl:
    """零参工厂，供 ``runtime.registry`` 与 ``bootstrap`` 探测。

    优先接入 Agent 02 的 SQLite 持久层（``providers`` 表），未就绪或接入
    失败时用内存仓库兜底（重启后配置不保留）。**本函数永不抛异常**——
    装配层拿到的必须是可用实例，而不是启动失败。
    """
    repository = _try_sqlite_provider_repository()
    if repository is None:
        logger.info("SQLite Provider 仓库不可用，使用内存仓库兜底（重启后配置不保留）")
        repository = InMemoryProviderRepository()
    else:
        logger.info("已接入 SQLite Provider 仓库：%s", type(repository).__name__)
    return ProviderServiceImpl(repository)


def create_model_router() -> ModelRouter:
    """创建角色→模型路由器（绑定表未就绪时自动降级为内存绑定）。"""
    providers, bindings = _try_sqlite_router_dependencies()
    return ModelRouter(providers, bindings)


def create_model_resource_manager() -> ModelResourceManager:
    """创建模型资源调度器（Provider 目录不可用时按云端默认额度工作）。"""
    providers, _ = _try_sqlite_router_dependencies()
    return ModelResourceManager(providers)


# ---------------------------------------------------------------------------
# 持久层接线（延迟导入，任何失败都静默降级）
# ---------------------------------------------------------------------------


def _try_sqlite_provider_repository() -> ProviderRepository | None:
    """尝试接入 Agent 02 的 ``providers`` 表仓库；失败返回 None。"""
    database = _try_open_database()
    if database is None:
        return None
    repository = getattr(database, "providers", None)
    if repository is None:
        logger.warning("Database 未暴露 providers 仓库，回退内存仓库")
        return None
    if all(hasattr(repository, name) for name in ("list_all", "get", "save", "delete")):
        return repository  # type: ignore[return-value]
    if all(hasattr(repository, name) for name in ("list", "get", "save", "delete")):
        return SQLiteProviderRepositoryAdapter(repository)
    logger.warning("providers 仓库形态无法识别，回退内存仓库")
    return None


def _try_sqlite_router_dependencies() -> tuple[object | None, ModelBindingRepository | None]:
    """返回 (Provider 目录, 绑定仓储)；持久层不可用时降级为 None/内存。"""
    database = _try_open_database()
    if database is None:
        return None, None
    providers = _try_sqlite_provider_repository()
    connections = getattr(database, "connections", None)
    if connections is None:
        logger.warning("Database 未暴露连接管理器，绑定仅在内存中生效")
        return providers, None
    return providers, SQLiteModelBindingRepository(connections)


def _try_open_database() -> object | None:
    """打开 Agent 02 的数据库；未就绪 / 失败返回 None。"""
    try:
        from nexus_ai.db import Database
    except Exception:  # noqa: BLE001 - ImportError 及加载期异常都走兜底
        return None
    try:
        from nexus_ai.core.config import get_app_paths

        db_path = get_app_paths().db_path
    except Exception:  # noqa: BLE001 - 配置异常时无法安全定位库文件
        logger.warning("无法解析数据库路径，回退内存仓库", exc_info=True)
        return None
    try:
        return Database(db_path)
    except Exception:  # noqa: BLE001
        logger.warning("nexus_ai.db.Database 构造失败，回退内存仓库", exc_info=True)
        return None
