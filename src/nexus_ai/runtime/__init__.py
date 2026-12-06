"""运行时装配与集成联调（Agent 08）。

* :mod:`adapters`     —— 持久层仓储 ↔ 各服务仓库协议的适配层（只做协议翻译）。
* :mod:`registry`     —— ServiceRegistry：按约定探测真实服务，Mock 兜底。
* :mod:`lifecycle`    —— AppLifecycle：按依赖顺序装配组件并统一 shutdown。
* :mod:`qasync_loop`  —— qasync 事件循环的安装与安全协程调度封装。

主控 / Agent 01 的 bootstrap 只需要：

    from nexus_ai.runtime.registry import ServiceRegistry
    from nexus_ai.ui.web_window import WebShellWindow

    registry = ServiceRegistry(extra_kwargs={"chat": {"repository": chat_repo}})
    services = registry.build_services()
    window = WebShellWindow(services, port=8777)
"""
from nexus_ai.runtime.adapters import (
    SqliteCharacterRepositoryAdapter,
    SqliteChatRepositoryAdapter,
    SqliteProviderRepositoryAdapter,
    make_memory_aware_character_provider,
)
from nexus_ai.runtime.lifecycle import AppLifecycle
from nexus_ai.runtime.registry import (
    EXPECTED_SLOT_COUNT,
    SLOT_CONVENTIONS,
    ServiceRegistry,
    SlotConvention,
    SlotReport,
    build_services,
)

__all__ = [
    "AppLifecycle",
    "EXPECTED_SLOT_COUNT",
    "SLOT_CONVENTIONS",
    "ServiceRegistry",
    "SlotConvention",
    "SlotReport",
    "SqliteCharacterRepositoryAdapter",
    "SqliteChatRepositoryAdapter",
    "SqliteProviderRepositoryAdapter",
    "build_services",
    "install_qasync",
    "make_memory_aware_character_provider",
    "run_with_qasync",
    "submit_to_loop",
]


def __getattr__(name: str):
    """qasync 只在 GUI 启动时需要；后端 sidecar 不导入 PySide6。"""
    if name in {"install_qasync", "run_with_qasync", "submit_to_loop"}:
        from nexus_ai.runtime import qasync_loop

        return getattr(qasync_loop, name)
    raise AttributeError(f"module 'nexus_ai.runtime' has no attribute {name!r}")
