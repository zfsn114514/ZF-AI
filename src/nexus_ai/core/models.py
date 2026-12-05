"""跨层共享数据类（**业务层唯一导入源**）。

来源与同步规则
--------------
本模块是 ``nexus_ai/ui/viewmodels/interfaces.py`` 中数据类的**同构副本**，
字段名、字段顺序、类型、默认值必须与之**逐字段完全一致**：

* ``interfaces.py`` 是 UI 侧提出的**接口契约**，归 Agent 09 所有，业务层不得修改。
* 业务层（``db`` / ``services`` / ``runtime``）**统一从 ``nexus_ai.core.models``
  导入**，避免直接依赖 UI 包。
* 二者的同构性由 ``tests/core/test_models.py`` 自动校验（对比
  ``dataclasses.fields``），任何一方改动而另一方未同步都会导致测试失败。

为什么是「副本」而不是「复用」
----------------------------
UI 包约定业务层不得 import ``nexus_ai.ui.*``（分层铁律）。因此契约数据类在
``core`` 中固化一份，UI 侧使用自己那份，两者结构一致即天然可互换——
所有消费者都以属性访问方式使用这些对象，不做跨模块 ``isinstance`` 判断。

线程契约
--------
这些数据类是**可变 dataclass**（UI 会就地修改 ``streaming`` / ``id`` 等字段），
因此**不是**线程安全的：跨线程传递时应视为只读，或由持有方串行化访问。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = [
    "Role",
    "ProviderState",
    "MemoryKind",
    "MemorySource",
    "Character",
    "ChatMessage",
    "Memory",
    "Relationship",
    "JournalEntry",
    "SimEvent",
    "PersonaSpec",
    "PersonaCompileResult",
    "PromptContext",
    "ModelBinding",
    "ProviderConfig",
    "ConnectionTestResult",
    "ProviderStatus",
    "LocalServer",
]

#: 消息角色
Role = Literal["user", "assistant", "system"]

#: Provider 连接状态机
ProviderState = Literal["disconnected", "connecting", "connected", "error"]

#: 记忆类型：事实 / 偏好 / 事件 / 关系
MemoryKind = Literal["fact", "preference", "event", "relationship"]

#: 记忆来源：手动添加 / 对话提取 / 导入
MemorySource = Literal["manual", "extracted", "import"]


@dataclass
class Character:
    """角色档案。"""

    id: str
    name: str
    persona: str = ""
    greeting: str = ""
    tags: list[str] = field(default_factory=list)
    avatar_color: str = ""  # 留空则由 UI 依据名字哈希生成
    avatar_path: str = ""   # 用户选择的头像文件路径
    model_id: str = ""
    # 语音：每个人物可以用自己的音色（空 = 用全局默认）
    voice_name: str = ""
    voice_rate: int = 0       # 语速 -10..10
    voice_volume: int = 80    # 音量 0..100
    created_at: str = ""
    updated_at: str = ""


@dataclass
class ChatMessage:
    """一条聊天消息。streaming=True 表示仍在生成中。"""

    id: str
    role: Role
    content: str
    streaming: bool = False
    timestamp: str = ""  # "HH:MM"，留空由 UI 显示时生成
    error: str = ""
    # 附件（目前只有图片）：
    # [{"kind": "image", "mime": ..., "name": ..., "path": ...}]
    attachments: list = field(default_factory=list)
    # 深度思考的推理过程（不进正文，单独展示）
    thinking: str = ""
    # 群聊中用于区分不同 AI 成员；普通单角色对话留空。
    speaker_name: str = ""


@dataclass
class Memory:
    """一条长期记忆。

    ``importance`` 取 0.0-1.0，用于列表排序与注入 System Prompt 时的
    token 预算裁剪（重要性高的优先进入上下文）。

    ``source`` 为 ``extracted`` 时表示由对话自动提炼，UI 应提示用户复核；
    ``manual`` 为手动添加，``import`` 来自角色包导入。
    """

    id: str
    character_id: str
    content: str
    kind: MemoryKind = "fact"
    importance: float = 0.5
    source: MemorySource = "manual"
    created_at: str = ""
    updated_at: str = ""
    source_message_id: str | None = None
    source_offset: int | None = None


@dataclass
class Relationship:
    """角色之间的关系状态。

    ``to_character_id == "__user__"`` 表示「角色 → 用户」的关系。
    ``affinity`` ∈ [-1, 1]（负值为敌意），``trust`` ∈ [0, 1]。

    注意关系是**有方向性**的：A→B 与 B→A 是两条独立记录。
    """

    id: str = ""
    from_character_id: str = ""
    to_character_id: str = ""
    affinity: float = 0.0
    trust: float = 0.0
    stage: str = "stranger"
    interactions: int = 0
    last_interaction: str = ""
    note: str = ""


@dataclass
class JournalEntry:
    """角色日记的一条记录（角色第一人称视角）。

    ``source`` 区分来源：``auto`` 为对话自动生成，``manual`` 为用户补写。
    """

    id: str = ""
    character_id: str = ""
    entry_date: str = ""  # YYYY-MM-DD
    content: str = ""
    mood: str = "calm"  # happy / calm / low
    source: str = "auto"  # auto / manual
    created_at: str = ""
    updated_at: str = ""


@dataclass
class SimEvent:
    """虚拟生活时间线上的一条事件。"""

    id: str = ""
    character_id: str = ""
    event_at: str = ""  # ISO 时间串
    summary: str = ""
    kind: str = "activity"


@dataclass(frozen=True)
class PersonaSpec:
    """结构化人格（业务层唯一数据源）。

    ``values`` / ``taboos`` / ``quirks`` 用元组而非列表，保证不可变——
    人格一旦定义就不该被就地修改，改动应产生新对象。

    持久化时序列化为 ``characters.persona`` 字段（JSON 字符串）；
    **向后兼容**：解析失败时整体当作纯文本描述（见 :meth:`from_text`）。
    """

    identity: str = ""
    background: str = ""
    speech_style: str = ""
    values: tuple[str, ...] = ()
    taboos: tuple[str, ...] = ()
    quirks: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "background": self.background,
            "speech_style": self.speech_style,
            "values": list(self.values),
            "taboos": list(self.taboos),
            "quirks": list(self.quirks),
        }

    def to_json(self) -> str:
        """序列化为 JSON 字符串（稳定排序，便于比对与去重）。"""
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_dict(cls, data: Any) -> "PersonaSpec":
        """从字典构造；未知键忽略，类型不符时回退默认值。"""
        if not isinstance(data, dict):
            return cls()

        def _text(key: str) -> str:
            value = data.get(key, "")
            return value.strip() if isinstance(value, str) else ""

        def _tuple(key: str) -> tuple[str, ...]:
            raw = data.get(key, ())
            if isinstance(raw, str):
                raw = [raw]
            if not isinstance(raw, (list, tuple, set)):
                return ()
            return tuple(str(item).strip() for item in raw if str(item).strip())

        return cls(
            identity=_text("identity"),
            background=_text("background"),
            speech_style=_text("speech_style"),
            values=_tuple("values"),
            taboos=_tuple("taboos"),
            quirks=_tuple("quirks"),
        )

    @classmethod
    def from_json(cls, text: str) -> "PersonaSpec":
        """解析 JSON 字符串；**解析失败则整体当作纯文本描述**（向后兼容）。"""
        raw = (text or "").strip()
        if not raw:
            return cls()
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return cls.from_text(raw)
        if not isinstance(data, dict):
            return cls.from_text(raw)
        return cls.from_dict(data)

    @classmethod
    def from_text(cls, text: str) -> "PersonaSpec":
        """把一段自由文本当作纯人格描述（整体放进 ``background``）。"""
        raw = (text or "").strip()
        if not raw:
            return cls()
        return cls(background=raw)

    def is_empty(self) -> bool:
        """是否没有任何人格内容。"""
        return not any(
            (
                self.identity,
                self.background,
                self.speech_style,
                self.values,
                self.taboos,
                self.quirks,
            )
        )


@dataclass
class PersonaCompileResult:
    """人格编译结果（System Prompt + 记忆注入明细）。"""

    prompt: str = ""
    token_estimate: int = 0
    injected_memories: list[Memory] = field(default_factory=list)
    compiler_available: bool = True
    note: str = ""


@dataclass
class ModelBinding:
    """角色 → 模型的绑定。"""

    character_id: str = ""
    provider_id: str = ""
    model_id: str = ""
    temperature: float = 0.7
    max_tokens: int = 2048
    source: str = "binding"  # binding / provider_default / fallback


@dataclass(frozen=True)
class PromptContext:
    """人格编译的输入上下文。

    把「谁在说话 + 什么人格 + 记得什么 + 对用户什么态度 + 现在几点」
    打包成一个不可变对象，交给 :class:`PersonaCompilerProtocol` 编译成
    System Prompt。这样编译器不依赖任何 UI 或持久化设施。
    """

    character: Character
    persona: PersonaSpec
    memories: tuple[Memory, ...] = ()
    relationship: Relationship | None = None
    virtual_now: str = ""
    user_nickname: str = "你"


@dataclass
class ProviderConfig:
    """模型 Provider 配置。"""

    id: str
    name: str
    provider_type: str = "openai_compatible"  # openai_compatible / ollama / custom
    base_url: str = ""
    api_key: str = ""
    model_id: str = ""
    enabled: bool = True


@dataclass
class ConnectionTestResult:
    """Provider 连接测试结果（由 test_connection 的回调投递）。"""

    ok: bool
    message: str = ""
    latency_ms: float = 0.0
    model_list: list[str] = field(default_factory=list)
    cancelled: bool = False


@dataclass
class ProviderStatus:
    """模型运行状态，用于状态指示与异常提示。"""

    state: ProviderState = "disconnected"
    provider_name: str = ""
    model_id: str = ""
    detail: str = ""


@dataclass(frozen=True)
class LocalServer:
    """探测到的本地模型服务（LM Studio / Ollama / llama.cpp 等）。

    由 ``services.providers.discovery`` 产出，UI 用来一键填写 Provider 配置。
    """

    name: str = ""              # 展示名，如 "LM Studio"
    base_url: str = ""          # OpenAI 兼容地址，如 "http://127.0.0.1:1234/v1"
    provider_type: str = "openai_compatible"
    models: tuple[str, ...] = ()  # 服务端已加载/可用的模型 ID
    requires_api_key: bool = False  # 服务可达但需要 API Key（探测时拿不到模型列表）
