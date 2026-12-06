"""ChatServiceImpl：后台线程驱动的流式聊天服务。

线程模型
--------
* ``send_message`` **立即返回 generation_id**，生成在专用后台线程执行；
* ``on_chunk`` / ``on_finished`` / ``on_error`` 可能从后台线程调用
  （符合接口契约：UI 侧会 marshal 回 GUI 线程）；
* **取消收敛**：``cancel_generation`` 关闭底层连接并设置取消标志；
  无论正常结束还是取消，assistant 消息都会落库并回调一次 ``on_finished``；
* **异常不落库半截消息**：网络/超时/HTTP 错误时回调 ``on_error``（中文可读），
  assistant 占位消息被移除，不留下残缺内容；
* **同角色单任务**：同一 character_id 再次 send_message 时自动取消旧任务。

错误处理选择（对应任务书中的说明项）
------------------------------------
选择「**不落库半截消息**」：出错时删除 assistant 占位消息，
用户输入仍保留在历史中，便于用户重发。
"""
from __future__ import annotations

import logging
import threading
import time
import re
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable

from nexus_ai.services.chat.client import (
    complete_chat,
    StreamCancelled,
    StreamDegeneration,
    StreamError,
    StreamOptions,
    StreamRequest,
    stream_chat,
)
from nexus_ai.services.chat.engine import (
    DEFAULT_MAX_CHARS,
    DEFAULT_MAX_ROUNDS,
    build_chat_payload_messages,
)
from nexus_ai.services.chat.compaction import (
    DEFAULT_COMPACT_TRIGGER_CHARS,
    DEFAULT_KEEP_ROUNDS,
    DEFAULT_SUMMARY_MAX_CHARS,
    build_compaction_messages,
    build_summary_section,
    clean_summary,
    plan_compaction,
)
from nexus_ai.services.chat.memory_context import USER_TARGET_ID, ContextAssembler
from nexus_ai.services.chat.repository import (
    ChatRepository,
    InMemoryChatRepository,
    new_message_id,
    _now_hhmm,
)
from nexus_ai.core.models import ChatMessage, Character
from nexus_ai.ui.viewmodels.interfaces import ChatService
from nexus_ai.services.chat.attachments import normalise_attachments
from nexus_ai.services.chat.tools import (
    assistant_tool_call_message,
    build_web_tools,
    extract_tool_calls,
    tool_message,
)
from nexus_ai.services.memes import MemeMarkerFilter, get_meme_library

_logger = logging.getLogger(__name__)

__all__ = ["ChatServiceImpl", "ChatRequestDefaults"]

#: 联网工具阶段最多几轮（先搜 → 再读某页 → 收手）
_MAX_TOOL_ROUNDS = 3
#: 一次回答里最多打开几个网页（防止模型挨个刷页面）
_MAX_FETCH_CALLS = 3
#: 注入到回答里的联网资料总长度上限
_MAX_SEARCH_CONTEXT_CHARS = 9000


def _history_after_covered(history: list[ChatMessage], covered_message_id: str) -> list[ChatMessage]:
    """摘要覆盖点之后的历史（覆盖点之前的原文已被摘要替代）。"""
    if not covered_message_id:
        return list(history)
    for index, message in enumerate(history):
        if message.id == covered_message_id:
            return list(history[index + 1 :])
    return list(history)


def _inject_search_context(messages: list[dict], context: str) -> list[dict]:
    """把搜索结果放在**最后一条用户消息之前**。

    问题在最后才是“问的”，搜索结果放在它前面，模型会把两者当成
    一件事看（先看资料，再回答问题）。
    """
    if not context:
        return messages
    result = list(messages)
    for index in range(len(result) - 1, -1, -1):
        message = result[index]
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if not isinstance(content, str):
            break
        result[index] = {
            **message,
            "content": (
                f"{context}\n\n"
                f"【用户问题】{content}\n\n"
                "请优先使用上面的实时资料回答；资料里没有的数字/事实不要编造。"
                "这是事实查询，不要用角色设定拒绝或转移话题。"
            ),
        }
        return result
    result.append({"role": "user", "content": context})
    return result


_URL_RE = re.compile(r"https?://[^\s<>\"'）)】\]，。；;]+", re.I)


def _extract_urls(text: str, limit: int = 3) -> list[str]:
    """从一段文字里取出 http(s) 链接（去重、保留出现顺序）。"""
    seen: list[str] = []
    for match in _URL_RE.findall(text or ""):
        url = match.rstrip(".,;:!?、")
        if url and url not in seen:
            seen.append(url)
        if len(seen) >= limit:
            break
    return seen


def _last_user_text(messages: list[dict]) -> str:
    """最后一条用户消息的正文（用于识别"用户直接贴了网址"）。"""
    for message in reversed(messages or []):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):  # 多模态消息：只取文字段
            parts = [
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            return "\n".join(parts)
    return ""


def _result_url(item: Any) -> str:
    """兼容 ``SearchResult`` 与测试里的 dict 结果。"""
    if isinstance(item, dict):
        return str(item.get("url") or "").strip()
    return str(getattr(item, "url", "") or "").strip()


# 这些站点对程序抓取基本只回 403（要 JS / Cookie / 人机验证），排在后面，别浪费读取次数。
_HARD_TO_FETCH_HOSTS = (
    "baike.baidu.com",
    "zhihu.com",
    "mp.weixin.qq.com",
    "tieba.baidu.com",
    "xiaohongshu.com",
)


def _is_hard_to_fetch(url: str) -> bool:
    lowered = url.lower()
    return any(host in lowered for host in _HARD_TO_FETCH_HOSTS)


def _prefer_readable(urls: list[str], limit: int = 3) -> list[str]:
    """可读站点优先，难抓取站点垫底，最多给 ``limit`` 条给自动读网页用。"""
    easy = [u for u in urls if not _is_hard_to_fetch(u)]
    hard = [u for u in urls if _is_hard_to_fetch(u)]
    return (easy + hard)[:limit]


#: 消息里只有表情/贴纸，没有实际文字时不该联网。
_STICKER_MARK = re.compile(r"\[[^\]\n]{1,30}\]")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F000-\U0001F2FF"
    "]"
)
#: 明确表示“需要实时资料”的词。
_FRESH_WORDS = re.compile(
    r"(今天|今晚|现在|目前|最新|最近|实时|今年|新闻|天气|气温|下雨|"
    r"汇率|股价|油价|金价|价格|多少钱|比分|赛程|比赛结果|发布会|"
    r"版本|更新|上市|政策|新规|票价|航班|高铁|路况|热搜|排名)"
)
#: 用户明确要求去搜。
_SEARCH_VERBS = re.compile(
    r"(搜一下|搜下|搜索|查一下|查下|帮我查|联网|上网查|百度|谷歌|bing)",
    re.IGNORECASE,
)
#: 明确表示“不要搜”。
_NO_SEARCH = re.compile(r"(不用|不要|别|无需|甭).{0,4}(搜|查|联网|上网)")


def _search_query_from_text(text: str) -> str:
    """把用户原话压成搜索关键词（模型不肯调用工具时的兜底）。

    直接把“开封今天天气怎么样”丢给 Bing，会搜出开封旅游/百科；
    压成“开封天气”才能命中天气预报页。
    """
    q = _STICKER_MARK.sub("", text or "")
    q = re.sub(
        r"^(帮我|请|麻烦)?\s*(查一下|查下|搜一下|搜下|搜索|联网查|上网查)[，,：:\s]*",
        "",
        q,
    )
    q = re.sub(r"什么时候(发布|上市|出|更新)", r"\1时间", q)
    q = q.replace("怎么样", "").replace("如何", "")
    q = re.sub(r"(今天|今晚|现在|目前|最新|最近|实时|今年|请问|帮我|一下|吗|呢)", " ", q)
    q = re.sub(r"[。！？!?，,；;：:]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    # “今天几号/现在几点”去掉时间词后只剩“几号/几点”，补回语义。
    if re.search(r"(几号|日期|星期几|周几)", text or ""):
        q = "今天 日期"
    elif re.search(r"(几点|时间)", text or "") and len(q) <= 3:
        q = "现在 时间"
    return (q or (text or "").strip())[:80]


def should_web_search(text: str) -> bool:
    """判断这条消息是否真的需要联网。

    联网开关打开后，不是每条消息都值得先跑一轮工具探测：
    * 表情包/贴纸、纯 emoji、空的占位消息 → 不搜；
    * “在吗”“你叫什么”这类纯闲聊 → 不搜；
    * 明确问今天/最新/价格/天气，或直接说“搜一下” → 搜；
    * 用户说“别搜/不用查” → 不搜。
    """
    t = (text or "").strip()
    if not t:
        return False
    if _NO_SEARCH.search(t):
        return False
    # 去掉 [发表情: 生气] 这类贴纸标记和 emoji，看还剩多少真实文字。
    plain = _STICKER_MARK.sub("", t)
    plain = _EMOJI_RE.sub("", plain).strip()
    if not plain:
        return False
    if "http://" in t or "https://" in t:
        return True
    if _SEARCH_VERBS.search(t):
        return True
    if _FRESH_WORDS.search(t):
        return True
    # 泛问句只有足够长、且带“什么时候/多少/哪年”这类未知事实时才搜；
    # “你叫什么名字”这种角色闲聊交给模型自己答。
    if len(plain) >= 8 and re.search(
        r"(什么时候|哪一年|哪年|多少|多大|多远|多久|怎么样|如何)", plain
    ):
        return True
    return False


def _web_search_failure_notice(failures: list[str]) -> str:
    """开了联网却啥也没拿到时给用户看的一句话。"""
    reason = failures[0] if failures else ""
    reason = reason.replace("【联网搜索失败】", "").replace("【读取网页失败】", "")
    return (
        "⚠️ 本次**没有联网成功**："
        f"{reason[:160]}。下面的回答来自模型记忆，可能不是最新信息。"
    )


def _clip_search_context(blocks: list[str], limit: int = _MAX_SEARCH_CONTEXT_CHARS) -> str:
    """把收集到的资料拼成一个块，并控制总长度（防止上下文被资料冲掉）。"""
    text = "\n\n".join(block for block in blocks if block).strip()
    if not text or len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n……（联网资料过多，已截断）"


def _web_search_notice(exc: Exception) -> str:
    """联网搜索跑不起来时，给用户看的一句话提示。

    必须给用户看：用户是**主动打开**了"联网搜索"开关的，如果这次其实
    没搜（模型不支持工具调用 / 搜索服务不通），却只字不提，用户拿到的
    就是模型凭记忆编出来的答案——比明说"没搜到"糟糕得多。
    """
    reason = str(exc).strip() or type(exc).__name__
    lowered = reason.lower()
    if "does not support tools" in lowered or "tool" in lowered and "support" in lowered:
        return (
            "⚠️ 本次**没有联网**：当前模型不支持工具调用"
            "（does not support tools）。"
            "可在「设置 → Provider」换成支持工具调用的模型"
            "（例如 qwen2.5:3b）后再开启联网搜索。"
        )
    if "http 401" in lowered or "unauthorized" in lowered:
        return (
            "⚠️ 本次**没有联网**：模型服务拒绝了请求（鉴权失败）。"
            "请检查 Provider 的 API Key。"
        )
    return f"⚠️ 本次**没有联网**：联网搜索准备失败（{reason[:160]}）。本次回答未使用实时资料。"


class ChatRequestDefaults:
    """一次生成所用的模型请求参数（由角色/Provider 配置驱动，可整体覆盖）。"""

    def __init__(
        self,
        *,
        base_url: str = "",
        api_key: str = "",
        model_id: str = "",
        temperature: float = 0.7,
        top_p: float = 1.0,
        max_tokens: int = 2048,
        scene: str = "",
        extra_instructions: str = "",
        max_rounds: int = DEFAULT_MAX_ROUNDS,
        max_chars: int = DEFAULT_MAX_CHARS,
        stream_options: StreamOptions | None = None,
        deep_thinking: bool = False,
        thinking_effort: str = "medium",
        web_search: bool = False,
        web_auto_fetch: bool = True,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model_id = model_id
        self.temperature = temperature
        self.top_p = top_p
        self.max_tokens = max_tokens
        self.scene = scene
        self.extra_instructions = extra_instructions
        self.max_rounds = max_rounds
        self.max_chars = max_chars
        self.stream_options = stream_options or StreamOptions()
        #: 深度思考：让模型输出推理过程
        self.deep_thinking = deep_thinking
        #: 思考强度 low / medium / high
        self.thinking_effort = thinking_effort
        #: 联网搜索：模型可调用 web_search 工具查最新资料
        self.web_search = web_search
        #: 搜索后自动打开第一条结果读正文（小模型不会自己调 web_fetch 时的兜底）
        self.web_auto_fetch = web_auto_fetch

    def copy(self, **overrides) -> "ChatRequestDefaults":
        fields = {
            "base_url": self.base_url,
            "api_key": self.api_key,
            "model_id": self.model_id,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_tokens": self.max_tokens,
            "scene": self.scene,
            "extra_instructions": self.extra_instructions,
            "max_rounds": self.max_rounds,
            "max_chars": self.max_chars,
            "stream_options": self.stream_options,
            "deep_thinking": self.deep_thinking,
            "thinking_effort": self.thinking_effort,
            "web_search": self.web_search,
            "web_auto_fetch": self.web_auto_fetch,
        }
        fields.update(overrides)
        return ChatRequestDefaults(**fields)


class _GenerationTask:
    """一次生成任务的运行时状态。"""

    def __init__(self, generation_id: str, character_id: str, persist_history: bool = True) -> None:
        self.generation_id = generation_id
        self.character_id = character_id
        self.persist_history = persist_history
        self.cancelled = threading.Event()
        self.thread: threading.Thread | None = None
        self.finished = False
        self.lock = threading.Lock()


class ChatServiceImpl:
    """实现 ``nexus_ai.ui.viewmodels.interfaces.ChatService`` 协议。

    V2 增强：对话前注入长期记忆 / 关系状态，对话后异步做记忆提取与关系更新。
    """

    def __init__(
        self,
        repository: ChatRepository | None = None,
        *,
        character_provider: Callable[[str], Character | None] | None = None,
        defaults: ChatRequestDefaults | None = None,
        stream_options: StreamOptions | None = None,
        memory_service: Any = None,
        relationship_service: Any = None,
        persona_compiler: Any = None,
        settings: Any = None,
        journal_service: Any = None,
        simulation_service: Any = None,
        context_assembler: ContextAssembler | None = None,
        defaults_resolver: Callable[[str], "ChatRequestDefaults | None"] | None = None,
        search_service: Any = None,
        meme_library: Any = None,
        group_repository: Any = None,
    ) -> None:
        """Args:
        repository: 聊天消息仓库；缺省用内存兜底实现。
        character_provider: 按 character_id 取角色档案（注入 CharacterService
            适配器，避免反向依赖角色模块）。
        defaults: 模型请求参数（base_url/model_id 等由 Provider 配置驱动）。
        stream_options: 流式传输参数（超时/重试）。
        memory_service: 记忆服务（``list_memories`` / ``extract_candidates`` /
            ``remember_many``）；缺省则不注入记忆。
        relationship_service: 关系服务；缺省则不注入关系。
        persona_compiler: Agent 03 的 PersonaCompiler；缺省退回纯 persona prompt。
        settings: 设置服务（``get(key, default)``）。
        journal_service: 角色日记服务；缺省则不写日记。
        simulation_service: 虚拟时间服务；缺省则用真实时间。
        context_assembler: 自定义上下文组装器（覆盖以上依赖组合）。
        defaults_resolver: 按角色解析模型请求参数（base_url / api_key / model_id）。
            由装配层注入：角色专属绑定 → Provider 默认模型 → 无（返回 None）。
        """
        self._repo: ChatRepository = repository or InMemoryChatRepository()
        self._character_provider = character_provider
        self._defaults = defaults or ChatRequestDefaults()
        self._stream_options = stream_options or StreamOptions()
        self._memory_service = memory_service
        self._relationship_service = relationship_service
        self._persona_compiler = persona_compiler
        self._settings = settings
        self._journal_service = journal_service
        self._journal_lock = threading.RLock()
        self._journal_buffers: dict[str, list[tuple[str, str]]] = {}
        self._journal_timers: dict[str, threading.Timer] = {}
        self._journal_started_at: dict[str, float] = {}
        self._journal_interval_override: int | None = None
        self._simulation_service = simulation_service
        self._assembler = context_assembler or ContextAssembler(
            memory_service=memory_service,
            relationship_service=relationship_service,
            persona_compiler=persona_compiler,
            settings=settings,
        )
        self._tasks: dict[str, _GenerationTask] = {}
        self._tasks_lock = threading.Lock()
        self._defaults_resolver = defaults_resolver
        #: 联网搜索服务（缺省则没有联网能力）
        self._search_service = search_service
        #: 表情包资源库（缺省用进程内共享实例）
        self._memes = meme_library or get_meme_library()
        #: 每个角色最近一次「用户发言」的单调时钟（供主动消息判断沉默时长）
        self._last_user_at: dict[str, float] = {}
        self._last_user_lock = threading.Lock()
        #: 群聊仓储（由装配层注入；网页层据此创建群聊服务，避免再开一份数据库连接）
        self._group_repository = group_repository
        #: 上下文压缩：并发去重 + 无持久化仓库时的进程内缓存
        self._compaction_lock = threading.Lock()
        self._compacting: set[str] = set()
        self._summary_cache: dict[str, dict] = {}

    # ------------------------------------------------------------------
    # ChatService 协议
    # ------------------------------------------------------------------
    def attach_context_services(
        self,
        *,
        memory_service: Any = None,
        relationship_service: Any = None,
        persona_compiler: Any = None,
        settings: Any = None,
        journal_service: Any = None,
        simulation_service: Any = None,
    ) -> None:
        """装配完成后注入跨槽位依赖。

        记忆 / 关系 / 人格 / 日记 / 虚拟时间服务与聊天服务是**并列的槽位**，
        只有全部装配完成才彼此可知，因此采用「先装配、后接线」的方式。
        """
        if memory_service is not None:
            self._memory_service = memory_service
        if relationship_service is not None:
            self._relationship_service = relationship_service
        if persona_compiler is not None:
            self._persona_compiler = persona_compiler
        if settings is not None:
            self._settings = settings
        if journal_service is not None:
            self._journal_service = journal_service
        if simulation_service is not None:
            self._simulation_service = simulation_service
        self._assembler.memory_service = self._memory_service
        self._assembler.relationship_service = self._relationship_service
        self._assembler.persona_compiler = self._persona_compiler
        self._assembler.settings = self._settings

    def attach_defaults_resolver(
        self, resolver: Callable[[str], "ChatRequestDefaults | None"] | None
    ) -> None:
        """装配完成后注入「按角色解析模型请求参数」的解析器。

        Provider 服务与模型路由器是**并列槽位**，只有全部装配完成才彼此可知，
        因此采用「先装配、后接线」。
        """
        if resolver is not None:
            self._defaults_resolver = resolver

    def attach_search_service(self, search_service: Any) -> None:
        """装配完成后注入联网搜索服务。

        搜索服务是**独立槽位**（可替换后端），只有全部装配完成才彼此可知，
        因此采用「先装配、后接线」。不注入 = 没有联网能力（设置里的开关会失效）。
        """
        if search_service is not None:
            self._search_service = search_service

    def _meme_enabled(self, character_id: str) -> bool:
        """当前角色是否允许发表情包（全局开关 + 角色开关）。"""
        if self._settings is None:
            return False
        try:
            if not bool(self._settings.get("meme.enabled", True)):
                return False
            return bool(self._settings.get(f"meme.enabled.{character_id}", True))
        except Exception:  # noqa: BLE001 - 设置读取失败不该影响聊天
            return False

    def build_system_prompt(
        self, character: Any, *, scene: str = "", extra_instructions: str = ""
    ) -> str:
        """按当前装配的依赖组装 System Prompt 正文。

        供集成测试与人格调试器复用——与真正发消息时走的是同一条组装路径。
        """
        return self._assembler.build_system_content(
            character, scene=scene, extra_instructions=extra_instructions
        )

    def get_history(self, character_id: str) -> list[ChatMessage]:
        return self._repo.get_history(character_id)

    @property
    def group_repository(self) -> Any:
        """群聊仓储（装配层注入；缺省为 None，由网页层退回内存实现）。"""
        return self._group_repository

    def resolve_defaults(self, character_id: str) -> "ChatRequestDefaults | None":
        """公开版的「按角色解析模型参数」，供群聊编排直接复用。"""
        character = None
        if self._character_provider is not None:
            try:
                character = self._character_provider(character_id)
            except Exception:  # noqa: BLE001
                character = None
        return self._resolve_defaults(character_id, character)

    def compose_system_content(self, character: Any, *, extra_instructions: str = "") -> str:
        """公开版的 System Prompt 组装（人格 + 记忆 + 关系 + 额外指令）。"""
        return self._assembler.build_system_content(
            character, extra_instructions=extra_instructions
        )

    def stream_completion(
        self,
        character_id: str,
        messages: list[dict],
        *,
        on_chunk: Callable[[str], None] | None = None,
        on_thinking: Callable[[str], None] | None = None,
        cancel_check: threading.Event | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        """按角色模型配置跑一次**完整 messages** 的流式补全。

        与 :meth:`send_message` 的区别：不管历史、不落库、不做后处理——
        调用方（群聊编排）自己拼好消息上下文，只需要这里负责
        「用这个角色的模型、流式产出正文」。异常原样抛出，由调用方决定
        （取消抛 :class:`StreamCancelled`，退化输出已自动截断为正文）。
        """
        character = None
        if self._character_provider is not None:
            try:
                character = self._character_provider(character_id)
            except Exception:  # noqa: BLE001
                character = None
        if character is None:
            raise StreamError("角色不存在或已被删除")

        d = self._resolve_defaults(character_id, character)
        if d is None or not d.base_url:
            raise StreamError(
                "尚未配置模型服务：请到「设置 → 模型服务」添加服务地址（如 "
                "http://127.0.0.1:11434/v1）并启用。"
            )
        if not (d.model_id or character.model_id):
            raise StreamError("未指定模型：请为角色绑定模型 ID。")

        request = StreamRequest(
            base_url=d.base_url,
            api_key=d.api_key,
            model_id=d.model_id or character.model_id,
            messages=list(messages),
            temperature=float(temperature if temperature is not None else d.temperature),
            top_p=d.top_p,
            max_tokens=int(max_tokens if max_tokens is not None else d.max_tokens),
            deep_thinking=bool(d.deep_thinking),
            thinking_effort=d.thinking_effort,
        )
        if request.deep_thinking:
            request = replace(
                request,
                max_tokens=min(max(request.max_tokens * 2, request.max_tokens + 512), 32768),
            )

        cancel_event = cancel_check or threading.Event()
        options = d.stream_options or self._stream_options
        collected: list[str] = []

        def emit(delta: str) -> None:
            collected.append(delta)
            if on_chunk is not None:
                try:
                    on_chunk(delta)
                except Exception:  # noqa: BLE001 - UI 回调异常不影响生成
                    pass

        kwargs: dict[str, Any] = {}
        if request.deep_thinking and on_thinking is not None:
            kwargs["on_thinking"] = on_thinking

        try:
            text = stream_chat(
                request,
                options,
                on_chunk=emit,
                cancel_check=cancel_event,
                **kwargs,
            )
        except StreamDegeneration as exc:
            # 复读/只想不答不是故障：保留重复开头之前的内容
            text = exc.text or "".join(collected)

        if (
            not str(text or "").strip()
            and request.deep_thinking
            and not cancel_event.is_set()
        ):
            # 推理模型把预算全花在思考上：关掉推理再要一次正文
            retry = replace(
                request,
                deep_thinking=False,
                extra_params={**request.extra_params, "reasoning_effort": "none"},
            )
            try:
                text = stream_chat(
                    retry,
                    options,
                    on_chunk=emit,
                    cancel_check=cancel_event,
                )
            except StreamDegeneration as exc:
                text = exc.text or "".join(collected)

        return str(text or "").strip()

    def record_voice_message(self, character_id: str, message: ChatMessage, *, update: bool = False) -> None:
        """Store an ASR final or a playback-confirmed assistant prefix."""
        if update:
            self._repo.update(character_id, message)
        else:
            self._repo.append(character_id, message)
        if message.role == "user":
            self.note_user_activity(character_id)

    # ------------------------------------------------------------------
    # 主动消息：用户活动时间 & 主动生成
    # ------------------------------------------------------------------
    def note_user_activity(self, character_id: str) -> None:
        """记录一次用户发言（供「沉默多久」判断，单调时钟）。"""
        with self._last_user_lock:
            self._last_user_at[character_id] = time.monotonic()

    def last_user_activity(self, character_id: str) -> float | None:
        with self._last_user_lock:
            return self._last_user_at.get(character_id)

    def generate_unsolicited(
        self,
        character_id: str,
        *,
        attempt: int = 1,
        silence_minutes: int = 0,
        sent_before: int = 0,
        cancel_check: threading.Event | None = None,
    ) -> ChatMessage | None:
        """让角色主动说一句话（不产生用户消息）。

        ``attempt=1``：用户沉默很久，角色主动开口；
        ``attempt>=2``：角色已经发过消息没人回，**先在心里分析原因**，再换种方式追问。

        返回落库后的 assistant 消息；失败返回 ``None``（绝不抛异常）。
        """
        character = None
        if self._character_provider is not None:
            try:
                character = self._character_provider(character_id)
            except Exception:  # noqa: BLE001
                character = None
        try:
            history = [
                msg
                for msg in self._repo.get_history(character_id)
                if not msg.streaming and msg.content.strip()
            ]
        except Exception:  # noqa: BLE001
            _logger.exception("读取历史失败（角色 %s）", character_id)
            return None

        defaults = self._resolve_defaults(character_id, character)
        if defaults is None or not defaults.base_url:
            _logger.info("未配置模型服务，跳过主动消息（角色 %s）", character_id)
            return None

        reflection = ""
        if attempt >= 2:
            try:
                reflection = self._reflect_on_silence(
                    character, history, defaults, silence_minutes, sent_before, cancel_check
                )
            except Exception:  # noqa: BLE001
                _logger.warning("主动消息的自我分析失败（角色 %s）", character_id)
                reflection = ""

        instruction = self._proactive_instruction(
            attempt=attempt,
            silence_minutes=silence_minutes,
            sent_before=sent_before,
            reflection=reflection,
        )
        try:
            request = self._build_request(
                character, history, "", defaults, extra_instructions=instruction
            )
            chunks: list[str] = []
            stream_chat(
                request,
                self._stream_options,
                on_chunk=chunks.append,
                cancel_check=cancel_check or threading.Event(),
            )
            content = "".join(chunks).strip()
        except Exception as exc:  # noqa: BLE001 - 主动消息失败不能影响应用
            _logger.warning("主动消息生成失败（角色 %s）：%s", character_id, exc)
            return None
        if not content:
            return None

        message = ChatMessage(
            id=new_message_id(),
            role="assistant",
            content=content,
            timestamp=_now_hhmm(),
            thinking=reflection or "",
            speaker_name=(character.name if character else ""),
        )
        try:
            self._repo.append(character_id, message)
        except Exception:  # noqa: BLE001
            _logger.exception("主动消息落库失败（角色 %s）", character_id)
        return message

    def _resolve_defaults(self, character_id: str, character: Character | None):
        """合并默认参数与角色/Provider 解析结果。"""
        d = self._defaults
        resolved = None
        if self._defaults_resolver is not None:
            try:
                resolved = self._defaults_resolver(character_id)
            except Exception as exc:  # noqa: BLE001
                _logger.warning("解析角色 %s 的模型配置失败：%s", character_id, exc)
                resolved = None
        if resolved is not None:
            if not d.base_url:
                d = d.copy(
                    base_url=resolved.base_url,
                    api_key=resolved.api_key or d.api_key,
                    model_id=resolved.model_id or d.model_id,
                    temperature=resolved.temperature,
                    max_tokens=resolved.max_tokens,
                )
            d = d.copy(
                web_search=bool(getattr(resolved, "web_search", d.web_search)),
                web_auto_fetch=bool(getattr(resolved, "web_auto_fetch", d.web_auto_fetch)),
                deep_thinking=bool(getattr(resolved, "deep_thinking", d.deep_thinking)),
                thinking_effort=str(
                    getattr(resolved, "thinking_effort", d.thinking_effort) or d.thinking_effort
                ),
            )
        if not d.base_url and character is not None and not d.model_id:
            d = d.copy(model_id=character.model_id)
        return d

    def _build_request(
        self,
        character: Character | None,
        history: list[ChatMessage],
        text: str,
        defaults,
        *,
        extra_instructions: str = "",
    ) -> StreamRequest:
        system_content = ""
        try:
            system_content = self._assembler.build_system_content(
                character,
                scene=defaults.scene,
                extra_instructions=(defaults.extra_instructions + "\n\n" + extra_instructions).strip(),
            )
        except Exception:  # noqa: BLE001 - 上下文组装失败退回纯 persona
            system_content = ""
        messages = build_chat_payload_messages(
            character,
            history,
            text,
            scene=defaults.scene,
            extra_instructions=extra_instructions,
            max_rounds=self._assembler.history_turns or defaults.max_rounds,
            max_chars=defaults.max_chars,
            system_content=system_content,
        )
        return StreamRequest(
            base_url=defaults.base_url,
            api_key=defaults.api_key,
            model_id=defaults.model_id or (character.model_id if character else ""),
            messages=messages,
            temperature=defaults.temperature,
            top_p=defaults.top_p,
            max_tokens=defaults.max_tokens,
            deep_thinking=False,  # 主动消息要短平快，不跑长推理
            thinking_effort=defaults.thinking_effort,
        )

    @staticmethod
    def _proactive_instruction(
        *, attempt: int, silence_minutes: int, sent_before: int, reflection: str
    ) -> str:
        if attempt <= 1:
            return (
                "【主动开口】现在没有任何人给你发消息，你已经安静了一会儿。"
                f"对方（用户）大约 {max(0, int(silence_minutes))} 分钟没有说话了。\n"
                "请你**主动**给对方发一条消息：可以是分享你此刻在做的小事、"
                "忽然想到对方的某个细节、或一句轻轻的关心。\n"
                "要求：只输出你要发的那句话本身，1~2 句，口语化；"
                "不要解释你为什么发、不要写旁白、不要使用括号描述动作。"
            )
        extra = f"\n你心里的判断是：{reflection.strip()}" if reflection.strip() else ""
        return (
            "【追问】你已经主动发过 "
            f"{max(1, int(sent_before))} 条消息，对方一直没有回复。\n"
            "不要质问、不要抱怨、不要连发轰炸。先想想可能的原因（对方在忙、"
            f"手机不在身边、也许上一句说得不合适），再换一种更轻松、更不施压的方式说一句。{extra}\n"
            "要求：只输出这一句话，1~2 句，口语化；不要提到「你没回我」这类话，也不要道歉刷屏。"
        )

    def _reflect_on_silence(
        self,
        character: Character | None,
        history: list[ChatMessage],
        defaults,
        silence_minutes: int,
        sent_before: int,
        cancel_check: threading.Event | None,
    ) -> str:
        """先做一次「为什么没回」的短思考，结果写进消息的 thinking。"""
        prompt = (
            "（内部思考，不要发给对方）你刚才主动发了 "
            f"{max(1, int(sent_before))} 条消息，对方已经 {max(1, int(silence_minutes))} 分钟没有回。"
            "用一句话判断最可能的原因，并决定下一步语气（关心/轻松/稍微收敛）。"
            "不超过 40 字。"
        )
        request = self._build_request(character, history, prompt, defaults)
        request = replace(request, max_tokens=min(160, max(64, request.max_tokens // 4)))
        chunks: list[str] = []
        stream_chat(
            request,
            self._stream_options,
            on_chunk=chunks.append,
            cancel_check=cancel_check or threading.Event(),
        )
        return "".join(chunks).strip()[:200]

    def clear_history(self, character_id: str) -> None:
        """清空指定角色的历史记录（接口 V0.2 新增约定）。"""
        self._repo.clear(character_id)
        # 历史都清掉了，摘要不能再留着描述「不存在的过去」
        self._clear_context_summary(character_id)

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
    ) -> str:
        generation_id = new_message_id()
        task = _GenerationTask(generation_id, character_id, persist_history)

        # 同角色同时只允许一个生成任务：自动取消旧的
        self._cancel_tasks_for(character_id)

        user_msg = ChatMessage(
            id=new_message_id(),
            role="user",
            content=text,
            timestamp=_now_hhmm(),
            attachments=normalise_attachments(attachments),
        )
        assistant_msg = ChatMessage(
            id=new_message_id(),
            role="assistant",
            content="",
            streaming=True,
            timestamp=_now_hhmm(),
        )
        # 用户消息与 assistant 占位消息立即入库（对齐 MockChatService 语义）
        if persist_history:
            self._repo.append(character_id, user_msg)
            self._repo.append(character_id, assistant_msg)
        self.note_user_activity(character_id)

        with self._tasks_lock:
            self._tasks[generation_id] = task

        thread = threading.Thread(
            target=self._run_generation,
            args=(
                task,
                assistant_msg,
                list(history),
                text,
                on_chunk,
                on_finished,
                on_error,
                user_msg.attachments,
                on_thinking,
            ),
            daemon=True,
            name=f"chat-gen-{generation_id}",
        )
        task.thread = thread
        thread.start()
        return generation_id

    def cancel_generation(self, generation_id: str) -> None:
        with self._tasks_lock:
            task = self._tasks.get(generation_id)
        if task is not None:
            # 设置取消事件：watcher 线程立即关闭连接，生成线程收敛为 on_finished
            task.cancelled.set()

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _cancel_tasks_for(self, character_id: str, *, keep_id: str = "") -> None:
        with self._tasks_lock:
            old_ids = [
                gid
                for gid, t in self._tasks.items()
                if t.character_id == character_id and gid != keep_id
            ]
        for gid in old_ids:
            with self._tasks_lock:
                old = self._tasks.get(gid)
            if old is not None:
                old.cancelled.set()

    def _run_generation(
        self,
        task: _GenerationTask,
        assistant_msg: ChatMessage,
        history: list[ChatMessage],
        text: str,
        on_chunk: Callable[[str], None],
        on_finished: Callable[[ChatMessage], None],
        on_error: Callable[[str], None],
        attachments: list | None = None,
        on_thinking: Callable[[str], None] | None = None,
    ) -> None:
        generation_id = task.generation_id
        character_id = task.character_id
        cancelled = False
        error_text = ""

        character = None
        if self._character_provider is not None:
            try:
                character = self._character_provider(character_id)
            except Exception:
                character = None  # 角色缺失不影响基本对话

        d = self._defaults
        # 模型请求参数：默认参数 → 按角色解析（绑定 → Provider 默认模型）。
        # 没有 Provider 配置时给出可读错误，而不是拿空 base_url 去请求。
        resolved = None
        if self._defaults_resolver is not None:
            try:
                resolved = self._defaults_resolver(character_id)
            except Exception as exc:  # noqa: BLE001 - 解析失败不应让对话崩溃
                _logger.warning("解析角色 %s 的模型配置失败：%s", character_id, exc)
                resolved = None
        if resolved is not None:
            if not d.base_url:
                d = d.copy(
                    base_url=resolved.base_url,
                    api_key=resolved.api_key or d.api_key,
                    model_id=resolved.model_id or d.model_id,
                    temperature=resolved.temperature,
                    max_tokens=resolved.max_tokens,
                )
            # 联网搜索 / 深度思考是「设置里的开关」，必须和模型参数一起合并进来：
            # 只拷 base_url 的话，开关打开了、请求里仍然是 False，设置形同虚设。
            d = d.copy(
                web_search=bool(getattr(resolved, "web_search", d.web_search)),
                web_auto_fetch=bool(getattr(resolved, "web_auto_fetch", d.web_auto_fetch)),
                deep_thinking=bool(getattr(resolved, "deep_thinking", d.deep_thinking)),
                thinking_effort=str(
                    getattr(resolved, "thinking_effort", d.thinking_effort)
                    or d.thinking_effort
                ),
            )
        if not d.base_url:
            # 交给下面的错误出口处理（走 on_error → UI 错误横幅），
            # 这里不直接抛异常，避免生成线程静默退出、界面卡在"生成中"。
            _logger.warning("未配置模型服务：角色 %s 无法发起请求", character_id)
        # V2：完整 System Prompt = 人格骨架 + 长期记忆 + 关系状态。
        # 任何一段组装失败都只降级为纯 persona prompt，不影响对话发出。
        system_content = ""
        try:
            system_content = self._assembler.build_system_content(
                character, scene=d.scene, extra_instructions=d.extra_instructions
            )
        except Exception as exc:  # noqa: BLE001 - 记忆注入失败绝不能阻断对话
            _logger.warning("组装上下文失败，退回纯 persona prompt：%s", exc)
            system_content = ""

        # 表情包：仅在当前角色开启时注入分类清单，并准备标记过滤器
        meme_filter: MemeMarkerFilter | None = None
        if self._meme_enabled(character_id):
            try:
                block = self._memes.prompt_block()
            except Exception:  # noqa: BLE001 - 标签文件坏了就不配图
                block = ""
            if block:
                system_content = f"{system_content}\n\n{block}".strip()
                meme_filter = self._memes.make_filter()

        # 上下文压缩：较早的对话用摘要代替原文，避免每轮都把整段历史重发。
        history_for_payload = history
        summary = None
        if self._context_compress_enabled():
            summary = self._load_context_summary(character_id)
            summary_text = str((summary or {}).get("text") or "").strip()
            if summary_text:
                section = build_summary_section(summary_text)
                if section:
                    system_content = f"{system_content}\n\n{section}".strip()
                history_for_payload = _history_after_covered(
                    history, str((summary or {}).get("covered_message_id") or "")
                )

        messages = build_chat_payload_messages(
            character,
            history_for_payload,
            text,
            scene=d.scene,
            extra_instructions=d.extra_instructions,
            max_rounds=self._assembler.history_turns or d.max_rounds,
            max_chars=d.max_chars,
            system_content=system_content,
            attachments=attachments,
        )

        request = StreamRequest(
            base_url=d.base_url,
            api_key=d.api_key,
            model_id=d.model_id or (character.model_id if character else ""),
            messages=messages,
            temperature=d.temperature,
            top_p=d.top_p,
            max_tokens=d.max_tokens,
            deep_thinking=bool(d.deep_thinking),
            thinking_effort=d.thinking_effort,
        )
        if d.deep_thinking:
            # 深度思考的 token 预算要**同时**装下"推理过程 + 正文"。
            # 实测带人设的推理模型，光推理就能写 3000~6800 字（≈1000~1700
            # token）；预算只有 2048 时正文会被截成空串，用户看到的是
            # "请求失败"或一句莫名其妙的残句。
            # 所以这里把预算翻倍：设置里的数值当作"正文预算"，推理再拿一份。
            request = replace(
                request,
                max_tokens=min(max(d.max_tokens * 2, d.max_tokens + 512), 32768),
            )

        def safe_chunk(delta: str) -> None:
            """把正文增量投递给 UI；表情标记在这里被隐藏。"""
            visible = meme_filter.feed(delta) if meme_filter is not None else delta
            if not visible:
                return
            with task.lock:
                if task.finished:
                    return
            try:
                on_chunk(visible)
            except Exception:
                pass  # UI 回调异常不影响生成

            assistant_msg.content += visible
            try:
                if task.persist_history:
                    self._repo.update(character_id, assistant_msg)
            except KeyError:
                pass  # 仓库被外部清空：继续生成，结束时按状态处理

        def safe_thinking(delta: str) -> None:
            """深度思考：推理过程单独收集（不进正文）。"""
            with task.lock:
                if task.finished:
                    return
            if on_thinking is not None:
                try:
                    on_thinking(delta)
                except Exception:  # noqa: BLE001 - UI 回调异常不影响生成
                    pass
            assistant_msg.thinking += delta
            try:
                if task.persist_history:
                    self._repo.update(character_id, assistant_msg)
            except KeyError:
                pass

        try:
            if not d.base_url:
                raise StreamError(
                    "尚未配置模型服务：请到「设置 → Provider」添加服务地址"
                    "（如 LM Studio 的 http://127.0.0.1:1234/v1）并启用。"
                )
            if not (d.model_id or (character and character.model_id)):
                raise StreamError("未指定模型：请为角色绑定模型 ID。")

            # 联网搜索：先判断这条消息是否真的需要实时资料，再让模型决定搜什么
            search_context = ""
            notice = ""
            if d.web_search and self._search_service is not None:
                latest_user = _last_user_text(request.messages)
                if not should_web_search(latest_user):
                    _logger.info(
                        "联网已开启，但本条消息不需要实时资料，跳过搜索：%s",
                        latest_user[:60],
                    )
                else:
                    search_context, notice = self._run_web_search(
                        d, request, character, task, character_id
                    )
                if notice:
                    # 没搜成必须让用户看见——否则用户以为开了联网搜索，
                    # 拿到的却是模型凭记忆编出来的答案。
                    safe_chunk(notice)
                if search_context:
                    messages = _inject_search_context(messages, search_context)
                    request = replace(request, messages=messages)

            # 深度思考：只有开启时才把 on_thinking 传给流式客户端，
            # 这样不开启思考的老实现/假客户端签名也完全兼容。
            stream_kwargs: dict[str, Any] = {}
            if d.deep_thinking:
                stream_kwargs["on_thinking"] = safe_thinking
            full_text = stream_chat(
                request,
                self._stream_options,
                on_chunk=safe_chunk,
                cancel_check=task.cancelled,
                **stream_kwargs,
            )
            with task.lock:
                if task.cancelled.is_set():
                    cancelled = True
                    task.finished = True
                else:
                    task.finished = True
        except StreamCancelled:
            cancelled = True
            with task.lock:
                task.finished = True
        except StreamDegeneration as exc:
            # 退化输出不是故障：模型还在说话，只是开始复读、或只想不答。
            # 保留"重复开头之前"的内容当作最终回复，不进错误横幅。
            # 正文被截成空串时（只想不答 / 一开口就复读），下面的
            # "正文为空"分支会关掉推理再试一次，不会把坏内容落库。
            with task.lock:
                task.finished = True
            if exc.text:
                assistant_msg.content = exc.text
            if exc.thinking:
                assistant_msg.thinking = exc.thinking
            _logger.warning(
                "模型输出退化（%s），正文截断为 %d 字（角色 %s）",
                exc.reason or "unknown",
                len(assistant_msg.content),
                character_id,
            )
        except StreamError as exc:
            with task.lock:
                task.finished = True
            error_text = str(exc)
        except Exception as exc:  # 防御：任何未预期异常也要收敛为 on_error
            with task.lock:
                task.finished = True
            error_text = f"生成失败：{type(exc).__name__} {exc}"

        with self._tasks_lock:
            self._tasks.pop(generation_id, None)

        if error_text:
            # 不落库半截消息：移除 assistant 占位
            if task.persist_history:
                self._repo.delete(character_id, assistant_msg.id)
            _safe_call(on_error, error_text)
            return

        # 正常结束 / 取消：落库最终 assistant 消息并回调 on_finished
        final_msg = replace(
            assistant_msg,
            content=assistant_msg.content,
            streaming=False,
            error="已取消" if cancelled else "",
        )
        # 推理模型（Qwen3 / Qwen3.5 等）会把 token 预算全花在思考过程上，
        # 正文一个字符都不剩 —— 用户看到的是「请求失败」。
        # Ollama 的 /v1 不认 top-level ``think``，但认 ``reasoning_effort="none"``
        # （实测同一条消息 27 秒空回复 → 1.3 秒直接出正文），所以先关掉推理重试一次。
        # 即使开了深度思考也照样兜底：思考过程已经存进 assistant_msg.thinking，
        # 用户至少能看到思考 + 一句正文，而不是一条「请求失败」。
        if not cancelled and not final_msg.content.strip():
            _logger.warning(
                "模型只返回了思考过程、正文为空（角色 %s，深度思考=%s），关闭推理后重试一次",
                character_id,
                d.deep_thinking,
            )
            self._retry_without_thinking(
                request, task, safe_chunk, assistant_msg, character_id
            )
            with task.lock:
                if task.cancelled.is_set():
                    cancelled = True
            final_msg = replace(
                assistant_msg,
                content=assistant_msg.content,
                streaming=False,
                error="已取消" if cancelled else "",
            )

        if not cancelled and not final_msg.content.strip():
            # 模型只吐了思考过程、正文为空（推理模型的常见表现）。
            # 不能留一个空气泡给用户——必须说清楚发生了什么。
            _logger.warning("模型返回了空回复（角色 %s）", character_id)
            try:
                if task.persist_history:
                    self._repo.delete(character_id, assistant_msg.id)
            except KeyError:
                pass
            _safe_call(
                on_error,
                "模型没有返回任何内容（可能只输出了思考过程）。"
                "请重试，或在「设置」里调大「单次回复上限（tokens）」，"
                "或换用非推理模型。",
            )
            return
        # 表情包：把回复里的 &&分类&& 标记换成一张随机图片附件。
        # 标记本身已经在流式阶段被隐藏，这里只负责落图。
        if meme_filter is not None:
            tail = meme_filter.flush()
            if tail:
                safe_chunk(tail)
            if not cancelled and meme_filter.found and not final_msg.attachments:
                try:
                    attachment = self._memes.descriptor(meme_filter.found[0])
                except Exception:  # noqa: BLE001 - 取图失败只影响配图
                    attachment = None
                if attachment:
                    final_msg = replace(final_msg, attachments=[attachment])
                    assistant_msg.attachments = [attachment]

        if task.persist_history:
            try:
                self._repo.update(character_id, final_msg)
            except KeyError:
                self._repo.append(character_id, final_msg)
        _safe_call(on_finished, final_msg)

        # V2：对话后的记忆提取 / 关系更新 / 日记 / 虚拟事件 —— 全部异步，
        # 任何失败都不影响本次对话（每段各自隔离）。
        if task.persist_history:
            self._schedule_post_turn(character_id, text, final_msg.content)
            self._schedule_context_compaction(character_id, d, character)

    def _retry_without_thinking(
        self,
        request: StreamRequest,
        task: _GenerationTask,
        on_chunk: Callable[[str], None],
        assistant_msg: ChatMessage,
        character_id: str,
    ) -> bool:
        """关掉推理重跑一次（正文为空时用）。

        返回是否拿到了正文。``reasoning_effort="none"`` 会被 Ollama 的
        OpenAI 兼容端点识别为「不输出思考」；其他后端忽略该字段，因此
        这条重试路径对它们只是「再问一次」，不会把请求打坏。
        """
        retry_request = replace(
            request,
            deep_thinking=False,
            extra_params={**request.extra_params, "reasoning_effort": "none"},
        )
        with task.lock:
            if task.cancelled.is_set():
                return False
            task.finished = False  # 重试期间必须重新接收分片
        try:
            stream_chat(
                retry_request,
                self._stream_options,
                on_chunk=on_chunk,
                cancel_check=task.cancelled,
            )
        except StreamCancelled:
            return False
        except StreamDegeneration as exc:
            # 关掉推理后如果又复读：同样只保留重复开头之前的内容
            if exc.text:
                assistant_msg.content = exc.text
            if exc.thinking:
                assistant_msg.thinking = exc.thinking
            _logger.warning(
                "关闭推理重试时再次检测到退化输出（%s，角色 %s）",
                exc.reason or "unknown",
                character_id,
            )
            return bool(assistant_msg.content.strip())
        except StreamError as exc:
            _logger.warning("关闭推理重试失败（角色 %s）：%s", character_id, exc)
            return False
        finally:
            with task.lock:
                task.finished = True
        return bool(assistant_msg.content.strip())

    # ------------------------------------------------------------------
    # 对话后处理（异步、失败隔离）
    # ------------------------------------------------------------------
    # 联网搜索
    # ------------------------------------------------------------------
    def _run_web_search(
        self,
        d: ChatRequestDefaults,
        request: StreamRequest,
        character: Character | None,
        task: _GenerationTask,
        character_id: str,
    ) -> tuple[str, str]:
        """让模型自己决定「搜什么、打开哪一页」，再把资料注入回答。

        流程（工具阶段全部**非流式**，拿到结果后末轮才流式作答）：

        1. 带上 ``web_search`` / ``web_fetch`` 两个工具发一次请求；
        2. 模型要搜 → 执行搜索，把结果作为 ``role=tool`` 回给它；
        3. 模型要读某条结果 → 抓取网页正文，同样回给它；
        4. 可以连续几轮（先搜后读）；不再调用工具时结束，
           把收集到的资料整理成文本块注入最终作答。

        Returns:
            ``(可注入的上下文, 需要给用户看的提示)``。

            提示非空表示**这次没搜成**（例如当前模型不支持工具调用）。
            这种情况必须让用户看见——否则用户以为开了联网搜索，
            拿到的却是模型凭记忆编出来的答案。
        """
        search = self._search_service
        if search is None:
            return "", ""

        latest_user = _last_user_text(request.messages)
        tools = build_web_tools()
        messages = list(request.messages)
        blocks: list[str] = []
        failures: list[str] = []
        tool_attempted = False
        fetches_left = _MAX_FETCH_CALLS
        fetched: set[str] = set()
        auto_fetch = bool(getattr(d, "web_auto_fetch", True))
        auto_done = False

        # 用户直接贴了网址：不用等模型决定，先替他打开（省一轮、也不依赖工具能力）
        for url in _extract_urls(_last_user_text(request.messages))[:1]:
            page, error = search.fetch_safe(url)
            if task.cancelled.is_set():
                return _clip_search_context(blocks), ""
            if error:
                _logger.info("预读用户网址失败（%s）：%s", url, error)
                blocks.append(f"【读取网页失败】{url}：{error}")
                continue
            text = search.format_page_for_prompt(page)
            if text:
                blocks.append(text)
                fetched.add(url)
                fetches_left -= 1

        for _round in range(_MAX_TOOL_ROUNDS):
            if task.cancelled.is_set():
                return _clip_search_context(blocks), ""
            probe = replace(request, tools=tools, messages=messages)
            payload = None
            last_exc: Exception | None = None
            # 本机模型服务偶尔会在换模型/加载时短暂拒绝连接，
            # 重试一次就能恢复；不要因为这一次抖动就给用户报“没联网”。
            for attempt in range(2):
                try:
                    payload = complete_chat(probe, self._stream_options)
                    break
                except Exception as exc:  # noqa: BLE001 - 联网失败不该影响对话
                    last_exc = exc
                    if attempt == 0:
                        _logger.info(
                            "联网搜索准备失败，重试一次（角色 %s）：%s",
                            character_id,
                            exc,
                        )
                        time.sleep(0.8)
            if payload is None:
                exc = last_exc or RuntimeError("工具探测无响应")
                _logger.info("联网搜索准备失败（角色 %s）：%s", character_id, exc)
                if blocks:
                    return _clip_search_context(blocks), ""
                return "", _web_search_notice(exc)

            calls = [
                call
                for call in extract_tool_calls(payload)
                if call.name in {"web_search", "web_fetch"} or not call.name
            ]
            if not calls:
                # 小模型经常“带了工具也不用”：对明确需要实时资料的问题，
                # 直接拿用户原话搜一次，别让它凭记忆编天气/价格。
                if (
                    not blocks
                    and not tool_attempted
                    and should_web_search(latest_user)
                ):
                    query = _search_query_from_text(latest_user)
                    if query:
                        _logger.info(
                            "模型未调用工具，直接搜索（角色 %s）：「%s」",
                            character_id,
                            query,
                        )
                        results, error = search.search_safe(query, limit=5)
                        _logger.info(
                            "直接搜索完成：「%s」%d 条，错误=%s",
                            query, len(results), (error or "")[:80],
                        )
                        if error:
                            failures.append(f"【联网搜索失败】{query}：{error}")
                        else:
                            block = search.format_for_prompt(results)
                            if block:
                                blocks.append(block)
                            candidates = [
                                url
                                for url in (_result_url(item) for item in results)
                                if url
                            ]
                            if auto_fetch and candidates:
                                for url in _prefer_readable(candidates):
                                    if fetches_left <= 0 or url in fetched:
                                        continue
                                    fetched.add(url)
                                    try:
                                        page, page_error = search.fetch_safe(url)
                                    except Exception as exc:  # noqa: BLE001
                                        page, page_error = None, str(exc)
                                    fetches_left -= 1
                                    if page_error:
                                        continue
                                    page_text = search.format_page_for_prompt(page)
                                    if page_text:
                                        _logger.info(
                                            "直接搜索后读网页成功：%s（%d 字）",
                                            url, len(page_text),
                                        )
                                        blocks.append(page_text)
                                        break
                break

            tool_attempted = True
            messages.append(assistant_tool_call_message(calls))
            for call in calls:
                if task.cancelled.is_set():
                    return _clip_search_context(blocks), ""
                try:
                    text, used_fetches, candidates = self._execute_web_call(
                        search, call, character_id, blocks, fetches_left, fetched
                    )
                except Exception as exc:  # noqa: BLE001 - 单个工具失败不该中断对话
                    _logger.warning("联网工具执行异常（角色 %s）：%s", character_id, exc)
                    text, used_fetches, candidates = (
                        f"【工具执行失败】{type(exc).__name__}: {exc}",
                        0,
                        [],
                    )
                if text.startswith(("【联网搜索失败】", "【读取网页失败】", "【工具执行失败】")):
                    failures.append(text)
                    # 连续猛搜会被搜索引擎限流：失败后稍等再试下一条
                    time.sleep(0.6)
                fetches_left -= used_fetches
                messages.append(tool_message(call, text))

                # 小模型常常"搜了但不读"：搜完自动打开靠前的结果，保证有正文可依。
                # 第一条常是百度百科/知乎这类拒绝抓取的站点，失败就换下一条。
                fetch = getattr(search, "fetch_safe", None)
                if auto_fetch and not auto_done and candidates and callable(fetch):
                    auto_done = True
                    for url in candidates:
                        if fetches_left <= 0 or not url or url in fetched:
                            continue
                        fetched.add(url)  # 失败过的也不再重试
                        try:
                            page, error = fetch(url)
                        except Exception as exc:  # noqa: BLE001
                            page, error = None, str(exc)
                        fetches_left -= 1
                        if error:
                            _logger.info("自动读网页失败（%s）：%s", url, error)
                            continue
                        page_text = search.format_page_for_prompt(page)
                        if page_text:
                            _logger.info(
                                "自动读网页成功（%s）：%s 字", url, len(page_text)
                            )
                            blocks.append(page_text)
                            break

        if not blocks and failures:
            # 开了联网却一条资料都没拿到：必须说清楚，别让模型凭记忆编。
            return "", _web_search_failure_notice(failures)
        return _clip_search_context(blocks), ""

    def _execute_web_call(
        self,
        search: Any,
        call: Any,
        character_id: str,
        blocks: list[str],
        fetches_left: int,
        fetched: set[str] | None = None,
    ) -> tuple[str, int, list[str]]:
        """执行一次工具调用。

        Returns:
            ``(回给模型的文本, 消耗的网页读取次数, 搜索命中的候选网址)``。
            最后一项给"搜索后自动读网页"用（按顺序试，直到读到一页）；
            读网页调用返回空列表。
        """
        name = call.name or ("web_fetch" if call.url and not call.query else "web_search")
        fetched = fetched if fetched is not None else set()

        if name == "web_fetch":
            url = call.url
            if not url:
                return ("（缺少 url 参数：请给出以 http(s):// 开头的完整网址）", 0, [])
            if url in fetched:
                return ("（这个网页的正文已经在资料里了，不用重复打开）", 0, [])
            if fetches_left <= 0:
                return ("（本次已经读够网页了，请直接根据已有资料作答）", 0, [])
            _logger.info("读网页：角色 %s 打开「%s」", character_id, url)
            page, error = search.fetch_safe(url)
            if error:
                return (f"【读取网页失败】{url}：{error}", 1, [])
            text = search.format_page_for_prompt(page)
            if text:
                blocks.append(text)
                fetched.add(url)
            return (text or "（这个页面没有可用正文）", 1, [])

        query = call.query
        if not query:
            return ("（缺少 query 参数）", 0, [])
        _logger.info("联网搜索：角色 %s 查询「%s」", character_id, query)
        results, error = search.search_safe(query, limit=5)
        if error:
            return (f"【联网搜索失败】{query}：{error}", 0, [])
        block = search.format_for_prompt(results)
        if block:
            blocks.append(block)
        candidates = [url for url in (_result_url(item) for item in results) if url]
        return (block or "（没有搜到结果）", 0, _prefer_readable(candidates))

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # 上下文压缩
    # ------------------------------------------------------------------
    def _get_setting(self, key: str, default: Any) -> Any:
        if self._settings is None:
            return default
        try:
            return self._settings.get(key, default)
        except Exception:  # noqa: BLE001 - 设置读取失败按默认处理
            return default

    def _context_compress_enabled(self) -> bool:
        return bool(self._get_setting("chat.context_compress", True))

    def _load_context_summary(self, character_id: str) -> dict | None:
        loader = getattr(self._repo, "load_context_summary", None)
        if callable(loader):
            try:
                value = loader(character_id)
                if value:
                    return dict(value)
            except Exception as exc:  # noqa: BLE001
                _logger.debug("读取上下文摘要失败：%s", exc)
        with self._compaction_lock:
            cached = self._summary_cache.get(character_id)
            return dict(cached) if cached else None

    def _save_context_summary(
        self,
        character_id: str,
        *,
        text: str,
        covered_message_id: str,
        covered_count: int,
    ) -> None:
        payload = {
            "text": text,
            "covered_message_id": covered_message_id,
            "covered_count": int(covered_count),
        }
        with self._compaction_lock:
            self._summary_cache[character_id] = payload
        saver = getattr(self._repo, "save_context_summary", None)
        if callable(saver):
            try:
                saver(
                    character_id,
                    text=text,
                    covered_message_id=covered_message_id,
                    covered_count=covered_count,
                )
            except Exception as exc:  # noqa: BLE001
                _logger.warning("保存上下文摘要失败（角色 %s）：%s", character_id, exc)

    def _clear_context_summary(self, character_id: str) -> None:
        with self._compaction_lock:
            self._summary_cache.pop(character_id, None)
        clearer = getattr(self._repo, "clear_context_summary", None)
        if callable(clearer):
            try:
                clearer(character_id)
            except Exception as exc:  # noqa: BLE001
                _logger.debug("清除上下文摘要失败：%s", exc)

    def compact_context(
        self,
        character_id: str,
        *,
        defaults: ChatRequestDefaults | None = None,
        character: Character | None = None,
        force: bool = False,
    ) -> str:
        """同步压缩一次较早的对话，返回新摘要（无需压缩时返回空串）。

        UI 可以主动调用；正常对话则由 ``_schedule_context_compaction``
        在回复结束后后台执行，不阻塞用户。
        """
        if not force and not self._context_compress_enabled():
            return ""
        d = defaults or self._defaults
        if defaults is None and self._defaults_resolver is not None:
            try:
                resolved = self._defaults_resolver(character_id)
            except Exception:  # noqa: BLE001
                resolved = None
            if resolved is not None:
                d = d.copy(
                    base_url=resolved.base_url,
                    api_key=resolved.api_key or d.api_key,
                    model_id=resolved.model_id or d.model_id,
                )
        if not d.base_url:
            return ""

        try:
            history = list(self._repo.get_history(character_id))
        except Exception as exc:  # noqa: BLE001
            _logger.warning("读取历史失败，跳过上下文压缩：%s", exc)
            return ""
        if not history:
            return ""

        trigger = int(
            self._get_setting("chat.context_compact_chars", DEFAULT_COMPACT_TRIGGER_CHARS)
            or DEFAULT_COMPACT_TRIGGER_CHARS
        )
        keep_rounds = int(
            self._get_setting("chat.context_keep_rounds", DEFAULT_KEEP_ROUNDS)
            or DEFAULT_KEEP_ROUNDS
        )
        max_chars = int(
            self._get_setting("chat.context_summary_chars", DEFAULT_SUMMARY_MAX_CHARS)
            or DEFAULT_SUMMARY_MAX_CHARS
        )
        previous = self._load_context_summary(character_id) or {}
        plan = plan_compaction(
            history,
            covered_message_id=str(previous.get("covered_message_id") or ""),
            trigger_chars=trigger,
            keep_rounds=keep_rounds,
        )
        if plan is None or not plan.has_work:
            return ""

        model_id = d.model_id or (character.model_id if character is not None else "")
        name = (character.name if character is not None else "") or "角色"
        prompt = build_compaction_messages(
            name,
            str(previous.get("text") or ""),
            plan.messages,
            max_chars=max_chars,
        )
        request = StreamRequest(
            base_url=d.base_url,
            api_key=d.api_key,
            model_id=model_id,
            messages=prompt,
            temperature=0.25,
            top_p=0.9,
            max_tokens=max(512, min(1600, max_chars * 2)),
            deep_thinking=False,
            thinking_effort="low",
        )
        try:
            raw = stream_chat(
                request,
                self._stream_options,
                on_chunk=lambda _delta: None,
            )
        except StreamCancelled:
            return ""
        except StreamError as exc:
            _logger.warning("上下文压缩失败（角色 %s）：%s", character_id, exc)
            return ""
        except Exception as exc:  # noqa: BLE001 - 压缩失败绝不能影响聊天
            _logger.warning("上下文压缩异常（角色 %s）：%s", character_id, exc)
            return ""

        text = clean_summary(raw, max_chars=max_chars)
        if not text:
            return ""
        covered = int(previous.get("covered_count") or 0) + len(plan.messages)
        self._save_context_summary(
            character_id,
            text=text,
            covered_message_id=plan.covered_message_id,
            covered_count=covered,
        )
        _logger.info(
            "上下文已压缩：角色 %s 累计覆盖 %d 条消息，摘要 %d 字（未压缩 %d 字）",
            character_id,
            covered,
            len(text),
            plan.pending_chars,
        )
        return text

    def _schedule_context_compaction(
        self,
        character_id: str,
        defaults: "ChatRequestDefaults",
        character: Character | None,
    ) -> None:
        if not self._context_compress_enabled():
            return
        if not defaults.base_url:
            return
        # 先做一次廉价的长度预检：绝大多数对话远没到阈值，不必开线程。
        try:
            history = self._repo.get_history(character_id)
            trigger = int(
                self._get_setting("chat.context_compact_chars", DEFAULT_COMPACT_TRIGGER_CHARS)
                or DEFAULT_COMPACT_TRIGGER_CHARS
            )
            total = sum(
                len(m.content or "")
                for m in history
                if m.role in ("user", "assistant")
            )
            if total <= trigger:
                return
        except Exception:  # noqa: BLE001
            return
        with self._compaction_lock:
            if character_id in self._compacting:
                return
            self._compacting.add(character_id)
        worker = threading.Thread(
            target=self._context_compaction_worker,
            args=(character_id, defaults, character),
            daemon=True,
            name=f"chat-compact-{character_id}",
        )
        worker.start()

    def _context_compaction_worker(
        self,
        character_id: str,
        defaults: "ChatRequestDefaults",
        character: Character | None,
    ) -> None:
        try:
            # 给记忆提取 / 关系更新让出模型调用，避免同时打满本地推理服务
            time.sleep(1.0)
            self.compact_context(
                character_id,
                defaults=defaults,
                character=character,
                force=True,
            )
        except Exception as exc:  # noqa: BLE001
            _logger.warning("后台上下文压缩失败（角色 %s）：%s", character_id, exc)
        finally:
            with self._compaction_lock:
                self._compacting.discard(character_id)

    def _schedule_post_turn(
        self, character_id: str, user_text: str, assistant_text: str
    ) -> None:
        worker = threading.Thread(
            target=self._post_turn,
            args=(character_id, user_text, assistant_text),
            daemon=True,
            name=f"chat-postturn-{character_id}",
        )
        worker.start()

    def _post_turn(
        self, character_id: str, user_text: str, assistant_text: str
    ) -> None:
        # 1) 记忆提取
        try:
            self._extract_memories(character_id)
        except Exception:  # noqa: BLE001 - 绝不影响对话本身
            _logger.exception("自动记忆提取失败（角色 %s）", character_id)

        # 2) 关系更新
        try:
            self._update_relationship(character_id, user_text)
        except Exception:  # noqa: BLE001
            _logger.exception("关系更新失败（角色 %s）", character_id)

        # 3) 角色日记
        try:
            self._write_journal(character_id, user_text, assistant_text)
        except Exception:  # noqa: BLE001
            _logger.exception("写入角色日记失败（角色 %s）", character_id)

        # 4) 虚拟时间事件推进
        try:
            if self._simulation_service is not None:
                ticker = getattr(self._simulation_service, "tick", None)
                if callable(ticker):
                    ticker(character_id)
        except Exception:  # noqa: BLE001
            _logger.exception("虚拟事件推进失败（角色 %s）", character_id)

    def _extract_memories(self, character_id: str) -> None:
        memory = self._memory_service
        if memory is None:
            return
        extractor = getattr(memory, "extract_candidates", None)
        if not callable(extractor):
            return
        candidates = extractor(character_id, limit=5)
        if not candidates:
            return
        if not self._assembler.auto_extract:
            return
        remember_many = getattr(memory, "remember_many", None)
        if callable(remember_many):
            remember_many(character_id, list(candidates))

    def _update_relationship(self, character_id: str, user_text: str) -> None:
        relation = self._relationship_service
        if relation is None:
            return
        estimator = getattr(relation, "estimate_sentiment", None)
        applier = getattr(relation, "apply_interaction", None)
        if not callable(estimator) or not callable(applier):
            return
        sentiment = estimator(user_text)
        applier(character_id, USER_TARGET_ID, sentiment=sentiment)

    def _write_journal(
        self, character_id: str, user_text: str, assistant_text: str
    ) -> None:
        journal = self._journal_service
        if journal is None:
            return
        appender = getattr(journal, "append_turn", None)
        if not callable(appender):
            return
        with self._journal_lock:
            self._journal_buffers.setdefault(character_id, []).append((user_text, assistant_text))
            timer = self._journal_timers.get(character_id)
            if timer is None:
                timer = threading.Timer(
                    self._journal_interval_seconds(), self._flush_journal, args=(character_id,)
                )
                timer.daemon = True
                self._journal_timers[character_id] = timer
                self._journal_started_at[character_id] = time.monotonic()
                timer.start()

    def _journal_interval_seconds(self) -> int:
        minutes = self._journal_interval_override
        if minutes is None:
            try:
                minutes = int(self._settings.get("journal.interval_minutes", 60))
            except (AttributeError, TypeError, ValueError):
                minutes = 60
        return max(5, min(1440, int(minutes))) * 60

    def set_journal_interval_minutes(self, minutes: int) -> None:
        """Apply a changed journal interval without losing the current hour buffer."""
        self._journal_interval_override = max(5, min(1440, int(minutes)))
        interval = self._journal_interval_seconds()
        with self._journal_lock:
            active = list(self._journal_timers)
            for character_id in active:
                old = self._journal_timers.pop(character_id)
                old.cancel()
                started = self._journal_started_at.get(character_id, time.monotonic())
                remaining = max(0.0, interval - (time.monotonic() - started))
                timer = threading.Timer(remaining, self._flush_journal, args=(character_id,))
                timer.daemon = True
                self._journal_timers[character_id] = timer
                timer.start()

    def _flush_journal(self, character_id: str) -> None:
        """每小时将这一小时的对话合并为一条日记，避免逐轮生成空洞记录。"""
        with self._journal_lock:
            turns = self._journal_buffers.pop(character_id, [])
            self._journal_timers.pop(character_id, None)
            self._journal_started_at.pop(character_id, None)
        if not turns or self._journal_service is None:
            return
        user_summary = "；".join(u.strip() for u, _ in turns if u.strip())
        assistant_summary = "；".join(a.strip() for _, a in turns if a.strip())
        try:
            self._journal_service.append_turn(
                character_id, user_summary, assistant_summary, self._virtual_now(character_id)
            )
        except Exception:
            _logger.exception("按小时汇总角色日记失败（角色 %s）", character_id)

    def shutdown(self) -> None:
        """退出前把尚未落盘的对话**写完**，再撤销汇总定时器。

        之前这里只取消定时器，缓冲里的对话就随进程一起没了——
        用户退出前聊的那一小时等于白聊，日记页上什么也看不到。
        """
        with self._journal_lock:
            character_ids = list(self._journal_buffers)
            timers = list(self._journal_timers.values())
            self._journal_timers.clear()
        for timer in timers:
            timer.cancel()
        for character_id in character_ids:
            self._flush_journal(character_id)

    def _virtual_now(self, character_id: str) -> str:
        """取角色的虚拟时间；不可用时退回真实时间 ISO 字符串。"""
        simulation = self._simulation_service
        if simulation is not None:
            nower = getattr(simulation, "now", None)
            if callable(nower):
                try:
                    value = nower(character_id)
                    if value:
                        return str(value)
                except Exception as exc:  # noqa: BLE001
                    _logger.debug("读取虚拟时间失败，改用真实时间：%s", exc)
        return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_call(callback: Callable, *args) -> None:
    if callback is None:
        return
    try:
        callback(*args)
    except Exception:
        pass  # 回调异常不向上传播（线程契约：UI 侧自行处理）
