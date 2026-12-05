"""数据类型：优先从 Agent 01 的 ``nexus_ai.core.models`` 导入。

协作约定（见 docs/agent_prompts/agent02_数据持久层.md）：不要等 Agent 01，
core 模块尚未就绪时回退到与 ``ui/viewmodels/interfaces.py`` 同构的本地定义，
保证本模块可独立测试。Agent 01 的 ``core/models.py`` 就绪后，这里的
``try`` 分支自动切换到共享数据源，Repository 代码无需改动。
"""
from __future__ import annotations

from dataclasses import dataclass, field

Role = str  # Literal["user", "assistant", "system"]，由 core / interfaces 收紧

try:  # 共享数据源（Agent 01）就绪时优先使用
    from nexus_ai.core.models import (  # type: ignore[attr-defined]
        Character,
        ChatMessage,
        Memory,
        ProviderConfig,
    )

    CORE_MODELS_READY: bool = True
except ImportError:
    CORE_MODELS_READY = False

    @dataclass
    class Memory:  # type: ignore[no-redef]
        """一条长期记忆（与 core.models.Memory 同构）。"""

        id: str
        character_id: str
        content: str
        kind: str = "fact"
        importance: float = 0.5
        source: str = "manual"
        created_at: str = ""
        updated_at: str = ""
        source_message_id: str | None = None
        source_offset: int | None = None

    @dataclass
    class Character:  # type: ignore[no-redef]
        """角色档案（与 ui/viewmodels/interfaces.py 同构）。"""

        id: str
        name: str
        persona: str = ""
        greeting: str = ""
        tags: list[str] = field(default_factory=list)
        avatar_color: str = ""  # 留空则由 UI 依据名字哈希生成
        model_id: str = ""
        created_at: str = ""
        updated_at: str = ""

    @dataclass
    class ChatMessage:  # type: ignore[no-redef]
        """一条聊天消息。streaming=True 表示仍在生成中。"""

        id: str
        role: Role
        content: str
        streaming: bool = False
        timestamp: str = ""  # "HH:MM"，留空由 UI 显示时生成
        error: str = ""

    @dataclass
    class ProviderConfig:  # type: ignore[no-redef]
        """模型 Provider 配置（与 ui/viewmodels/interfaces.py 同构）。"""

        id: str
        name: str
        provider_type: str = "openai_compatible"  # openai_compatible / ollama / custom
        base_url: str = ""
        api_key: str = ""
        model_id: str = ""
        enabled: bool = True


__all__ = [
    "Character",
    "ChatMessage",
    "Memory",
    "ProviderConfig",
    "Relationship",
    "JournalEntry",
    "SimClock",
    "SimEvent",
    "ModelBinding",
    "Role",
    "CORE_MODELS_READY",
    "V2_CORE_MODELS_READY",
]


# ---------------------------------------------------------------------------
# V0.2 新模型（关系 / 日记 / 虚拟时钟 / 模型绑定）
# ---------------------------------------------------------------------------
# 与上面分开 try：core.models 若只补了其中一部分，不能让已就绪的
# Character/ChatMessage/Memory/ProviderConfig 一起退回回退定义。

try:  # Agent 01 补齐 core 定义后自动切换
    from nexus_ai.core.models import (  # type: ignore[attr-defined]
        JournalEntry,
        ModelBinding,
        Relationship,
        SimEvent,
    )

    V2_CORE_MODELS_READY: bool = True
except ImportError:
    V2_CORE_MODELS_READY = False

    @dataclass
    class Relationship:  # type: ignore[no-redef]
        """角色之间（或角色对用户）的有向关系。"""

        id: str = ""
        from_character_id: str = ""
        to_character_id: str = ""
        affinity: float = 0.0
        trust: float = 0.5
        stage: str = "stranger"
        interactions: int = 0
        note: str = ""
        last_interaction: str = ""
        created_at: str = ""
        updated_at: str = ""

    @dataclass
    class JournalEntry:  # type: ignore[no-redef]
        """角色日记条目。entry_date 为角色本地日 'YYYY-MM-DD'。"""

        id: str = ""
        character_id: str = ""
        entry_date: str = ""
        content: str = ""
        mood: str = ""
        source: str = "auto"
        created_at: str = ""
        updated_at: str = ""

    @dataclass
    class SimEvent:  # type: ignore[no-redef]
        """生活事件流条目。event_at 为虚拟时间。"""

        id: str = ""
        character_id: str = ""
        event_at: str = ""
        summary: str = ""
        kind: str = "activity"
        created_at: str = ""

    @dataclass
    class ModelBinding:  # type: ignore[no-redef]
        """角色 → 模型绑定。"""

        character_id: str = ""
        provider_id: str = ""
        model_id: str = ""
        temperature: float = 0.7
        max_tokens: int = 2048
        source: str = "binding"
        updated_at: str = ""


try:  # core 目前没有 SimClock；若将来补齐会自动切换
    from nexus_ai.core.models import SimClock  # type: ignore[attr-defined]

    SIM_CLOCK_CORE_READY: bool = True
except ImportError:
    SIM_CLOCK_CORE_READY = False

    @dataclass
    class SimClock:  # type: ignore[no-redef]
        """角色虚拟时钟。"""

        character_id: str = ""
        virtual_now: str = ""
        last_real_time: str = ""
        speed: float = 1.0
        updated_at: str = ""


__all__ += ["SIM_CLOCK_CORE_READY"]
