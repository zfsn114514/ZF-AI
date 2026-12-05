"""UI ↔ 业务层接口契约（Interface Requirements）。

本模块是 Agent 09（UI）向主控提出的**接口需求**。UI 层绝不直接执行 SQL、
绝不直接调用模型 HTTP API、绝不在按钮回调中同步执行耗时任务——所有业务
能力都通过本模块定义的 Service 协议注入。

线程契约
--------
* 所有 ``on_xxx`` 回调**可能来自任意线程**（例如 Provider 线程）。
  UI 侧 ViewModel 会通过 Qt 信号把回调 marshal 回 GUI 线程，业务侧无需关心。
* 业务方法应当立即返回，把耗时工作放到自己的线程/异步循环中，
  并通过回调汇报结果。UI 侧不阻塞等待。

数据类
------
数据类优先从共享源 ``nexus_ai.core.models``（Agent 01）导入；core 模块
尚未就绪时回退到本模块内的同构定义，保证 UI 任何时候都可独立运行。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal, Protocol, runtime_checkable

Role = Literal["user", "assistant", "system"]

ProviderState = Literal["disconnected", "connecting", "connected", "error"]

try:  # 共享数据源（Agent 01）就绪时优先使用
    from nexus_ai.core.models import (  # type: ignore[attr-defined]
        Character as _CoreCharacter,
        ChatMessage as _CoreChatMessage,
        ConnectionTestResult as _CoreConnectionTestResult,
        Memory as _CoreMemory,
        ProviderConfig as _CoreProviderConfig,
        ProviderStatus as _CoreProviderStatus,
    )
except ImportError:
    _CoreCharacter = _CoreChatMessage = _CoreProviderConfig = None
    _CoreConnectionTestResult = _CoreProviderStatus = None
    _CoreMemory = None

#: V0.2 新增数据类（关系 / 日记 / 虚拟事件 / 人格 / 模型绑定）——
#: core.models 若已提供则直接使用，否则回退到本模块的同构定义。
try:
    from nexus_ai.core.models import (  # type: ignore[attr-defined]
        JournalEntry as _CoreJournalEntry,
        LocalServer as _CoreLocalServer,
        ModelBinding as _CoreModelBinding,
        PersonaCompileResult as _CorePersonaCompileResult,
        PersonaSpec as _CorePersonaSpec,
        PromptContext as _CorePromptContext,
        Relationship as _CoreRelationship,
        SimEvent as _CoreSimEvent,
    )
except ImportError:
    _CoreJournalEntry = _CoreModelBinding = None
    _CorePersonaCompileResult = _CorePersonaSpec = None
    _CorePromptContext = None
    _CoreRelationship = _CoreSimEvent = None
    _CoreLocalServer = None

CORE_MODELS_READY = _CoreCharacter is not None
CORE_V2_MODELS_READY = _CoreRelationship is not None


if CORE_MODELS_READY:
    Character = _CoreCharacter
    ChatMessage = _CoreChatMessage
    ProviderConfig = _CoreProviderConfig
    ConnectionTestResult = _CoreConnectionTestResult
    ProviderStatus = _CoreProviderStatus
    Memory = _CoreMemory
else:  # 兼容回退：与 core.models 约定同构的本地定义
    @dataclass
    class Character:  # type: ignore[no-redef]
        """角色档案。"""

        id: str
        name: str
        persona: str = ""
        greeting: str = ""
        tags: list[str] = field(default_factory=list)
        avatar_color: str = ""  # 留空则由 UI 依据名字哈希生成
        avatar_path: str = ""
        model_id: str = ""
        voice_name: str = ""
        voice_rate: int = 0
        voice_volume: int = 80
        created_at: str = ""
        updated_at: str = ""

    @dataclass
    class ChatMessage:  # type: ignore[no-redef]
        """一条聊天消息。streaming=True 表示仍在生成中。"""

        id: str
        role: Role
        content: str
        streaming: bool = False
        timestamp: str = ""  # "HH:MM"，给 UI 展示用
        error: str = ""
        # 附件（目前只有图片）：
        # [{"kind": "image", "mime": ..., "name": ..., "path": ...}]
        attachments: list = field(default_factory=list)
        thinking: str = ""
        speaker_name: str = ""

    @dataclass
    class ProviderConfig:  # type: ignore[no-redef]
        """模型 Provider 配置。"""

        id: str
        name: str
        provider_type: str = "openai_compatible"  # openai_compatible / ollama / custom
        base_url: str = ""
        api_key: str = ""
        model_id: str = ""
        enabled: bool = True

    @dataclass
    class ConnectionTestResult:  # type: ignore[no-redef]
        """Provider 连接测试结果（由 test_connection 的回调投递）。"""

        ok: bool
        message: str = ""
        latency_ms: float = 0.0
        model_list: list[str] = field(default_factory=list)
        cancelled: bool = False

    @dataclass
    class ProviderStatus:  # type: ignore[no-redef]
        """模型运行状态，用于状态指示与异常提示。"""

        state: ProviderState = "disconnected"
        provider_name: str = ""
        model_id: str = ""
        detail: str = ""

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


# ---------------------------------------------------------------------------
# V0.2 数据类：关系 / 日记 / 虚拟事件 / 人格 / 编译结果 / 模型绑定
# ---------------------------------------------------------------------------

#: 用户在关系表里的特殊 id（与业务层约定一致）
USER_ID = "__user__"

if CORE_V2_MODELS_READY:
    Relationship = _CoreRelationship
    JournalEntry = _CoreJournalEntry
    SimEvent = _CoreSimEvent
    PersonaSpec = _CorePersonaSpec
    PersonaCompileResult = _CorePersonaCompileResult
    ModelBinding = _CoreModelBinding
    PromptContext = _CorePromptContext
else:

    @dataclass
    class Relationship:  # type: ignore[no-redef]
        """角色之间的关系状态。

        ``to_character_id == "__user__"`` 表示「角色 → 用户」的关系。
        ``affinity`` ∈ [-1, 1]（负值为敌意），``trust`` ∈ [0, 1]。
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
    class JournalEntry:  # type: ignore[no-redef]
        """角色日记的一条记录（角色第一人称视角）。"""

        id: str = ""
        character_id: str = ""
        entry_date: str = ""  # YYYY-MM-DD
        content: str = ""
        mood: str = "calm"  # happy / calm / low
        source: str = "auto"  # auto / manual
        created_at: str = ""
        updated_at: str = ""

    @dataclass
    class SimEvent:  # type: ignore[no-redef]
        """虚拟生活时间线上的一条事件。"""

        id: str = ""
        character_id: str = ""
        event_at: str = ""  # ISO 时间串
        summary: str = ""
        kind: str = "activity"

    @dataclass(frozen=True)
    class PersonaSpec:  # type: ignore[no-redef]
        """结构化人格（与 services.characters.persona.PersonaSpec 同构）。"""

        identity: str = ""
        background: str = ""
        speech_style: str = ""
        values: tuple[str, ...] = ()
        taboos: tuple[str, ...] = ()
        quirks: tuple[str, ...] = ()

    @dataclass
    class PersonaCompileResult:  # type: ignore[no-redef]
        """人格编译结果（System Prompt + 记忆注入明细）。"""

        prompt: str = ""
        token_estimate: int = 0
        injected_memories: list[Memory] = field(default_factory=list)
        compiler_available: bool = True
        note: str = ""

    @dataclass
    class ModelBinding:  # type: ignore[no-redef]
        """角色 → 模型的绑定。"""

        character_id: str = ""
        provider_id: str = ""
        model_id: str = ""
        temperature: float = 0.7
        max_tokens: int = 2048
        source: str = "binding"  # binding / provider_default / fallback

    @dataclass(frozen=True)
    class PromptContext:  # type: ignore[no-redef]
        """人格编译的输入上下文（与 core.models.PromptContext 同构）。"""

        character: Character
        persona: PersonaSpec
        memories: tuple[Memory, ...] = ()
        relationship: Relationship | None = None
        virtual_now: str = ""
        user_nickname: str = "你"


# ---------------------------------------------------------------------------
# 本地模型服务（与 V2 数据类解耦：core 未提供时用本地定义）
# ---------------------------------------------------------------------------
if _CoreLocalServer is not None:
    LocalServer = _CoreLocalServer
else:
    @dataclass(frozen=True)
    class LocalServer:  # type: ignore[no-redef]
        """探测到的本地模型服务（LM Studio / Ollama / llama.cpp）。"""

        name: str = ""
        base_url: str = ""
        provider_type: str = "openai_compatible"
        models: tuple[str, ...] = ()
        requires_api_key: bool = False


# ---------------------------------------------------------------------------
# Service 协议
# ---------------------------------------------------------------------------

@runtime_checkable
class CharacterService(Protocol):
    """角色档案服务（由业务 Agent 提供）。"""

    def list_characters(self) -> list[Character]: ...

    def get_character(self, character_id: str) -> Character | None: ...

    def save_character(self, character: Character) -> Character: ...

    def delete_character(self, character_id: str) -> None: ...


@runtime_checkable
class ChatService(Protocol):
    """聊天服务。流式输出通过回调投递。

    send_message 立即返回 generation_id；
    on_chunk(content_delta) 在生成过程中多次回调；
    on_finished(message) 在生成正常结束或被取消后回调一次；
    on_error(error_text) 在失败时回调一次（之后不再回调）。
    """

    def get_history(self, character_id: str) -> list[ChatMessage]: ...

    def send_message(
        self,
        character_id: str,
        history: list[ChatMessage],
        text: str,
        *,
        on_chunk: Callable[[str], None],
        on_finished: Callable[[ChatMessage], None],
        on_error: Callable[[str], None],
        attachments: list | None = None,
        on_thinking: Callable[[str], None] | None = None,
        persist_history: bool = True,
    ) -> str: ...

    def cancel_generation(self, generation_id: str) -> None: ...

    def clear_history(self, character_id: str) -> None:
        """清空指定角色的历史记录（V0.2 新增约定）。

        实现为可选能力：业务侧暂未提供时，UI 通过 ``hasattr`` 探测后
        仅清空界面消息，不会调用缺失的方法。
        """
        ...


@runtime_checkable
class ProviderService(Protocol):
    """模型 Provider 服务。

    test_connection 立即返回 test_id，结果通过 on_result 回调投递（一次）。
    subscribe_status 注册状态监听：Provider 状态变化时以 ProviderStatus 调用。
    """

    def get_status(self) -> ProviderStatus: ...

    def subscribe_status(self, callback: Callable[[ProviderStatus], None]) -> None: ...

    def list_providers(self) -> list[ProviderConfig]: ...

    def save_provider(self, config: ProviderConfig) -> ProviderConfig: ...

    def test_connection(
        self, config: ProviderConfig, on_result: Callable[[ConnectionTestResult], None]
    ) -> str: ...

    def cancel_test(self, test_id: str) -> None: ...

    def fetch_models(
        self, config: ProviderConfig, *, timeout: float = 8.0
    ) -> list[str]:
        """只拉取模型列表（不探测状态、不写缓存）。

        供配置界面的「扫描模型」使用：用户填完接口地址就能看到可选项。
        失败时抛异常（由 ViewModel 转成可读提示）。
        """
        ...

    def detect_local_servers(self, *, timeout: float = 2.0) -> list[LocalServer]:
        """探测本机常见端口上的模型服务（LM Studio / Ollama / llama.cpp）。

        供 UI「一键接入本地模型」使用；探测不到时返回空列表，**不抛异常**。
        """
        ...


@runtime_checkable
class SettingsService(Protocol):
    """键值设置服务。"""

    def get(self, key: str, default=None): ...

    def set(self, key: str, value) -> None: ...


@runtime_checkable
class VoiceService(Protocol):
    """语音服务（ASR / TTS）。

    start_listening 立即返回 listen_id；
    on_partial(text) 中间识别结果（可多次）；
    on_final(text) 最终识别结果（一次）；
    on_error(error_text) 失败回调。

    朗读（``speak``）是**另一条独立能力**：ASR 不可用（没装麦克风依赖）
    不代表 TTS 不可用，所以两者各有各的可用性判断。
    """

    def is_available(self) -> bool: ...

    def availability(self) -> tuple[bool, str]:
        """``(语音输入是否可用, 原因/安装指引)``。"""
        ...

    def tts_available(self) -> tuple[bool, str]:
        """``(朗读是否可用, 原因/安装指引)``。"""
        ...

    def start_listening(
        self,
        on_partial: Callable[[str], None],
        on_final: Callable[[str], None],
        on_error: Callable[[str], None],
        *,
        continuous: bool = False,
        on_level: Callable[[float], None] | None = None,
    ) -> str:
        """开始聆听。

        ``continuous=True`` 表示**持续聆听**——一句话说完（静音判段）
        不结束会话，而是接着听下一句，直到 ``stop_listening()``。
        实时语音模式需要它；普通的一次性语音输入用默认的 ``False``。

        ``on_level``：可选的**麦克风电平**回调（0..1），用于界面上的
        语音球指示。实时语音模式用它显示"现在听到多少声音"。
        """
        ...

    def stop_listening(self) -> None: ...

    def speak(
        self,
        text: str,
        *,
        voice: str = "",
        rate: int = 0,
        volume: int = 80,
        on_done: Callable[[], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> str:
        """朗读一段文本，返回 speak_id；不可用时返回空串并回调 on_error。"""
        ...

    def stop_speaking(self) -> None:
        """打断当前朗读（幂等）。"""
        ...

    def list_voices(self) -> list[str]:
        """列出可用的朗读音色（空列表 = 后端不支持选音色）。"""
        ...


@runtime_checkable
class MemoryService(Protocol):
    """长期记忆服务（V0.2 新增）。

    记忆归属单一角色，跨角色不可见。全部方法**同步立即返回**（本地 SQLite
    查询，单次 <10ms）；唯一可能耗时的是 ``extract_candidates``，它需要
    扫描历史对话，实现方应保证在 200ms 内返回或自行降级为采样扫描。

    ``importance`` 语义：0.0-1.0，越高越优先注入 System Prompt。
    """

    def list_memories(
        self, character_id: str, kind: str | None = None
    ) -> list[Memory]:
        """列出某角色的有效记忆，按重要性倒序。

        :param kind: 只返回指定类型（fact/preference/event/relationship）；
            传 None 返回全部。
        """
        ...

    def add_memory(
        self,
        character_id: str,
        content: str,
        kind: str = "fact",
        importance: float = 0.5,
    ) -> Memory:
        """新增一条记忆（source='manual'）。content 为空抛 ValueError。"""
        ...

    def update_memory(
        self,
        memory_id: str,
        content: str | None = None,
        kind: str | None = None,
        importance: float | None = None,
    ) -> Memory:
        """编辑记忆。只更新显式传入的字段；memory_id 不存在抛 KeyError。"""
        ...

    def delete_memory(self, memory_id: str) -> None:
        """软删除记忆（可从"已遗忘"视图恢复）。不存在抛 KeyError。"""
        ...

    def extract_candidates(
        self, character_id: str, limit: int = 20
    ) -> list[Memory]:
        """从历史对话提炼**候选**记忆，返回的对象尚未入库（id 为空串）。

        调用方确认后应使用 ``remember_many`` 以保留来源。实现方须自行去重：
        与已有记忆高度相似的候选不应返回。
        """
        ...

    def remember_many(self, character_id: str, candidates: list[Memory]) -> list[Memory]: ...

    def source_utterance(self, memory: Memory) -> tuple[str, str] | None: ...

    def get_stats(self, character_id: str) -> dict:
        """记忆概况：``{"total": int, "by_kind": {kind: count}, "avg_importance": float}``。"""
        ...


# ---------------------------------------------------------------------------
# V0.2 新增协议
# ---------------------------------------------------------------------------
# 说明：``RelationshipService`` / ``JournalService`` / ``SimulationService`` /
# ``PersonaCompilerProtocol`` 的**权威定义在本文件下方**（由 Agent 01 统一
# 预置，与 Agent 02/03/04 的服务实现一一对应），此处不重复定义，避免两份
# 签名不一致导致运行时探测失败。UI 代码请直接使用下方那组协议。


@runtime_checkable
class RelationshipService(Protocol):
    """角色关系服务（V0.2，Agent 03 实现）。

    关系**有方向性**：``from_character_id`` → ``to_character_id``。
    ``to_character_id == USER_ID``（"__user__"）表示「角色 → 用户」的关系。
    """

    def get(self, from_character_id: str, to_character_id: str) -> Relationship:
        """取关系；不存在时返回一条默认的 stranger 关系（不抛异常）。"""
        ...

    def list_for(self, character_id: str) -> list[Relationship]:
        """列出与该角色相关的全部关系（无论方向）。"""
        ...

    def apply_interaction(
        self,
        from_character_id: str,
        to_character_id: str,
        *,
        sentiment: float,
        weight: float = 1.0,
    ) -> Relationship:
        """一次互动后更新关系。sentiment ∈ [-1, 1]。"""
        ...

    def estimate_sentiment(self, text: str) -> float:
        """轻量情感估计（离线可算，无模型依赖），返回 [-1, 1]。"""
        ...


@runtime_checkable
class JournalService(Protocol):
    """角色日记服务（V0.2，Agent 04 实现）。

    日记是**角色第一人称视角**的记录，不是对话记录的副本。
    """

    def list_entries(self, character_id: str, limit: int = 30) -> list[JournalEntry]: ...
    def get_or_create_today(self, character_id: str, virtual_now: str) -> JournalEntry: ...
    def append_turn(
        self,
        character_id: str,
        user_text: str,
        assistant_text: str,
        virtual_now: str,
    ) -> JournalEntry:
        """把一轮对话并入当天日记（同一天多次调用是追加，不是新建）。"""
        ...
    def add_manual(self, character_id: str, content: str) -> JournalEntry: ...
    def delete_entry(self, entry_id: str) -> None: ...


@runtime_checkable
class SimulationService(Protocol):
    """虚拟生活服务（V0.2，Agent 04 实现）。

    关闭软件期间虚拟时间按真实时间差 × 流速 继续推进（ADR-05）。
    """

    def now(self, character_id: str) -> str:
        """返回角色当前的虚拟时间（ISO8601 字符串）。"""
        ...

    def advance(self, character_id: str, seconds: float) -> str:
        """把虚拟时间向前推指定秒数，返回新的虚拟时间。"""
        ...

    def tick(self, character_id: str) -> list[SimEvent]:
        """按虚拟时间生成生活事件（确定性，不依赖模型）。"""
        ...

    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]: ...


@runtime_checkable
class PersonaCompilerProtocol(Protocol):
    """人格编译器（V0.2，Agent 03 实现）。

    把「结构化人格 + 记忆 + 关系 + 虚拟时间」编译成 System Prompt。
    编译必须是**确定性**的：同样的上下文编译两次结果完全一致。
    """

    def compile(
        self, context: PromptContext, *, max_tokens: int = 1200
    ) -> PersonaCompileResult:
        """编译 System Prompt。超出预算时从最不重要的记忆开始丢弃。"""
        ...


@dataclass
class Services:
    """主控注入的真实 Service 集合；为 None 的槽位由 UI 使用 Mock 兜底。

    V0.2 槽位扩展说明（由 Agent 01 统一预置，避免各 Agent 抢改本文件）
    ------------------------------------------------------------------
    以下 4 个槽位**已提前声明**，对应 Agent 直接实现服务并在
    ``runtime/registry.py`` 与 ``bootstrap.py`` 的槽位表里注册即可，
    **不要再修改本文件的 Services 定义**（避免并行冲突）：

    ==========  ==========================================  ============
    槽位        负责 Agent                                  工厂函数名
    ==========  ==========================================  ============
    relationship  Agent 03                                  create_relationship_service
    journal       Agent 04                                  create_journal_service
    simulation    Agent 04                                  create_simulation_service
    persona       Agent 03                                  create_persona_compiler
    ==========  ==========================================  ============

    协议定义同样已在下方给出（``RelationshipService`` / ``JournalService`` /
    ``SimulationService`` / ``PersonaCompiler``），各 Agent 按协议实现即可。

    槽位为 None 时 UI 必须使用 Mock 兜底，不得崩溃。
    """

    characters: CharacterService | None = None
    chat: ChatService | None = None
    providers: ProviderService | None = None
    settings: SettingsService | None = None
    voice: VoiceService | None = None
    memory: MemoryService | None = None
    relationship: RelationshipService | None = None
    journal: JournalService | None = None
    simulation: SimulationService | None = None
    persona: PersonaCompilerProtocol | None = None
