"""聊天引擎与流式生成（Agent 04）。

模块结构
--------
- ``engine``         : system prompt 拼装与上下文窗口管理（纯逻辑，可独立测试）
- ``client``         : OpenAI 兼容 SSE 流式客户端
- ``repository``     : 聊天消息仓库协议 + 内存兜底实现
- ``memory_context`` : V2 记忆 / 关系注入编译器（ContextAssembler）
- ``service``        : ChatServiceImpl（实现 ``nexus_ai.ui.viewmodels.interfaces.ChatService``）
"""
from .memory_context import (
    DEFAULT_MEMORY_INJECT_BUDGET_TOKENS,
    DEFAULT_MEMORY_INJECT_MAX_ITEMS,
    KIND_LABELS,
    MIN_INJECT_IMPORTANCE,
    USER_TARGET_ID,
    ContextAssembler,
    build_memory_section,
    build_relationship_section,
)
from .service import ChatRequestDefaults, ChatServiceImpl

__all__ = [
    "ChatServiceImpl",
    "ChatRequestDefaults",
    "ContextAssembler",
    "build_memory_section",
    "build_relationship_section",
    "create_chat_service",
    "KIND_LABELS",
    "MIN_IMPORTANCE",
    "MIN_INJECT_IMPORTANCE",
    "DEFAULT_MEMORY_INJECT_BUDGET_TOKENS",
    "DEFAULT_MEMORY_INJECT_MAX_ITEMS",
    "USER_TARGET_ID",
]


def create_chat_service(
    repository=None,
    *,
    character_provider=None,
    defaults: ChatRequestDefaults | None = None,
    stream_options=None,
    memory_service=None,
    relationship_service=None,
    persona_compiler=None,
    settings=None,
    journal_service=None,
    simulation_service=None,
    context_assembler=None,
    search_service=None,
    group_repository=None,
) -> ChatServiceImpl:
    """创建聊天服务（``runtime.registry`` 按此约定名探测，**零参可调用**）。

    所有依赖都是可选的：缺任何一项只是少一段注入内容，不影响对话本身。
    ``repository`` 缺省用内存仓库；装配层会通过它把 SQLite 消息仓储注入，
    使聊天记录真正落库（P0-2）。
    """
    return ChatServiceImpl(
        repository,
        character_provider=character_provider,
        defaults=defaults,
        stream_options=stream_options,
        memory_service=memory_service,
        relationship_service=relationship_service,
        persona_compiler=persona_compiler,
        settings=settings,
        journal_service=journal_service,
        simulation_service=simulation_service,
        context_assembler=context_assembler,
        search_service=search_service,
        group_repository=group_repository,
    )
