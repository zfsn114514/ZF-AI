"""记忆 / 关系注入编译器（V2）。

职责
----
在调用模型**之前**把「角色视角所需的上下文」编译进 System Prompt：

1. **人格骨架**：优先用 Agent 03 的 ``PersonaCompiler``；不可用时退回本模块
   的纯 persona prompt（``engine.build_system_prompt``）。
2. **长期记忆**：按 ``importance`` 降序注入，低于阈值的丢弃，超预算从尾部丢。
3. **角色 → 用户的关系**：把关系状态编译成一行可读描述。

降级铁律
--------
``MemoryService`` / ``RelationshipService`` / ``PersonaCompiler`` **任一不可用
或抛异常，都只降级、不抛错**——记忆注入失败绝不能导致对话发不出去。
"""
from __future__ import annotations

import inspect
import logging
from typing import Any, Callable, Iterable, Sequence

from .engine import build_system_prompt

_logger = logging.getLogger(__name__)

__all__ = [
    "KIND_LABELS",
    "MIN_INJECT_IMPORTANCE",
    "DEFAULT_MEMORY_INJECT_BUDGET_TOKENS",
    "DEFAULT_MEMORY_INJECT_MAX_ITEMS",
    "DEFAULT_CHAT_HISTORY_TURNS",
    "CHARS_PER_TOKEN",
    "USER_TARGET_ID",
    "ContextAssembler",
    "build_memory_section",
    "build_relationship_section",
]

#: 记忆类型 → 中文标签（与 UI 的 ``memory_vm.KIND_BADGES`` 保持一致）
KIND_LABELS: dict[str, str] = {
    "fact": "事实",
    "preference": "偏好",
    "relationship": "关系",
    "event": "事件",
}

#: 重要性低于该值的记忆视为噪音，不注入
MIN_INJECT_IMPORTANCE: float = 0.3

#: 默认注入 token 预算（设置项 ``memory.inject_budget_tokens``）
DEFAULT_MEMORY_INJECT_BUDGET_TOKENS: int = 1200

#: 默认注入条数上限（设置项 ``memory.inject_max_items``）
DEFAULT_MEMORY_INJECT_MAX_ITEMS: int = 8

#: 默认保留的对话轮数（设置项 ``chat.history_turns``）
DEFAULT_CHAT_HISTORY_TURNS: int = 10

#: token → 字符的换算系数（中文约 1 字 ≈ 0.7 token，这里保守取 1.5 字符/token）
CHARS_PER_TOKEN: float = 1.5

#: 用户在关系系统中的固定标识
USER_TARGET_ID: str = "__user__"

_MEMORY_HEADER = "【关于用户的记忆】"
_RELATIONSHIP_HEADER = "【与用户的关系】"


# ---------------------------------------------------------------------------
# 设置读取（全部带默认值，缺设置服务也能工作）
# ---------------------------------------------------------------------------
def _setting(settings: Any, key: str, default: Any) -> Any:
    if settings is None:
        return default
    getter = getattr(settings, "get", None)
    if getter is None:
        return default
    try:
        value = getter(key, default)
    except TypeError:
        try:
            value = getter(key)
        except Exception:  # noqa: BLE001 - 设置服务异常只降级
            return default
    except Exception:  # noqa: BLE001
        return default
    if value is None:
        return default
    return value


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 记忆小节编译
# ---------------------------------------------------------------------------
def _memory_sort_key(item: Any) -> tuple[float, str]:
    importance = getattr(item, "importance", 0.0)
    try:
        score = float(importance)
    except (TypeError, ValueError):
        score = 0.0
    created = str(getattr(item, "created_at", "") or "")
    return (-score, created)


def _memory_kind(item: Any) -> str:
    kind = str(getattr(item, "kind", "") or "fact")
    return KIND_LABELS.get(kind, KIND_LABELS["fact"])


def build_memory_section(
    memories: Iterable[Any] | None,
    *,
    max_items: int = DEFAULT_MEMORY_INJECT_MAX_ITEMS,
    budget_tokens: int = DEFAULT_MEMORY_INJECT_BUDGET_TOKENS,
    min_importance: float = MIN_INJECT_IMPORTANCE,
) -> str:
    """编译「关于用户的记忆」小节。

    规则（严格按 V2 验收要求）：
    * 按 ``importance`` 降序；
    * 低于 ``min_importance``（默认 0.3）不注入；
    * 条数上限 ``max_items``；
    * 超出预算时**从尾部丢**，**绝不截断单条记忆的字符串**；
    * 每条格式 ``- [偏好] 用户对花生过敏``；
    * 没有可用记忆时返回空串（**不出现空标题**）。
    """
    if not memories:
        return ""

    items = [m for m in memories if str(getattr(m, "content", "") or "").strip()]
    if not items:
        return ""

    items.sort(key=_memory_sort_key)

    budget_chars = max(0, int(budget_tokens * CHARS_PER_TOKEN))
    selected: list[str] = []
    used = 0
    for item in items:
        if len(selected) >= max_items:
            break
        try:
            importance = float(getattr(item, "importance", 0.0))
        except (TypeError, ValueError):
            importance = 0.0
        if importance < min_importance:
            break  # 已按重要性降序，后面的只会更低
        content = str(getattr(item, "content", "") or "").strip()
        line = f"- [{_memory_kind(item)}] {content}"
        # 预算不足则从尾部丢弃（保持前缀完整，不截断单条）
        if used + len(line) > budget_chars:
            break
        selected.append(line)
        used += len(line)

    if not selected:
        return ""
    return "\n".join([_MEMORY_HEADER, *selected])


# ---------------------------------------------------------------------------
# 关系小节编译
# ---------------------------------------------------------------------------
_RELATIONSHIP_METHODS = (
    "get_relationship",
    "get_relationship_state",
    "get_state",
    "relationship",
    "describe_relationship",
)


def _call_flexible(func: Callable, *arg_candidates: tuple) -> Any:
    """按候选参数组合调用，尽最大努力拿到结果；失败返回 None。"""
    last_error: Exception | None = None
    for args in arg_candidates:
        try:
            return func(*args)
        except TypeError as exc:
            last_error = exc
            continue
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            break
    if last_error is not None:
        _logger.debug("关系服务调用失败：%s", last_error)
    return None


def _relationship_state(service: Any, character_id: str, user_id: str) -> Any:
    """尽力获取角色 → 用户的关系状态。"""
    if service is None:
        return None
    for name in _RELATIONSHIP_METHODS:
        method = getattr(service, name, None)
        if not callable(method):
            continue
        result = _call_flexible(
            method,
            (character_id, user_id),
            (character_id,),
            (),
        )
        if result is not None:
            return result
    return None


def _rel_field(state: Any, *names: str) -> str:
    for name in names:
        if isinstance(state, dict):
            if name in state and state[name] not in (None, ""):
                return str(state[name])
            continue
        value = getattr(state, name, None)
        if value not in (None, ""):
            return str(value)
    return ""


def build_relationship_section(state: Any) -> str:
    """把关系状态编译成一行可读描述；无可用信息返回空串。"""
    if state is None:
        return ""
    parts: list[str] = []
    stage = _rel_field(state, "stage", "tier", "stage_name", "level")
    affinity = _rel_field(state, "affinity", "favorability", "score", "points")
    summary = _rel_field(state, "notes", "note", "summary", "description")
    if stage:
        parts.append(f"阶段：{stage}")
    if affinity:
        parts.append(f"好感：{affinity}")
    if summary:
        parts.append(summary)
    if not parts:
        return ""
    return "\n".join([_RELATIONSHIP_HEADER, "；".join(parts)])


# ---------------------------------------------------------------------------
# 人格骨架编译
# ---------------------------------------------------------------------------
_PERSONA_METHODS = ("compile", "compile_persona", "build", "render")


def _compile_persona(compiler: Any, character: Any, character_id: str) -> str:
    """调用 PersonaCompiler；任何失败都返回空串（调用方退回纯 persona）。"""
    if compiler is None:
        return ""
    for name in _PERSONA_METHODS:
        method = getattr(compiler, name, None)
        if not callable(method):
            continue
        try:
            params = inspect.signature(method).parameters
        except (TypeError, ValueError):
            params = {}
        kwargs: dict[str, Any] = {}
        if "character_id" in params:
            kwargs["character_id"] = character_id
        if "character" in params:
            kwargs["character"] = character
        for args in ((character,), (character_id,), ()):
            try:
                result = method(*args, **kwargs)
            except TypeError:
                continue
            except Exception as exc:  # noqa: BLE001 - 降级
                _logger.warning("PersonaCompiler 调用失败，降级为纯 persona：%s", exc)
                return ""
            if isinstance(result, str) and result.strip():
                return result
            if result is not None:
                return str(result)
    return ""


# ---------------------------------------------------------------------------
# 组装器
# ---------------------------------------------------------------------------
class ContextAssembler:
    """把人格、记忆、关系、对话历史编译成模型请求的 messages 数组。

    所有外部依赖都是**可选**的：缺任何一项都只是少一段内容，
    不会抛异常（这是「记忆注入不得影响对话」的硬要求）。
    """

    def __init__(
        self,
        *,
        memory_service: Any = None,
        relationship_service: Any = None,
        persona_compiler: Any = None,
        settings: Any = None,
        user_id: str = USER_TARGET_ID,
    ) -> None:
        self.memory_service = memory_service
        self.relationship_service = relationship_service
        self.persona_compiler = persona_compiler
        self.settings = settings
        self.user_id = user_id

    # -- 设置项 --------------------------------------------------------
    @property
    def budget_tokens(self) -> int:
        return _as_int(
            _setting(self.settings, "memory.inject_budget_tokens",
                     DEFAULT_MEMORY_INJECT_BUDGET_TOKENS),
            DEFAULT_MEMORY_INJECT_BUDGET_TOKENS,
        )

    @property
    def max_items(self) -> int:
        return _as_int(
            _setting(self.settings, "memory.inject_max_items",
                     DEFAULT_MEMORY_INJECT_MAX_ITEMS),
            DEFAULT_MEMORY_INJECT_MAX_ITEMS,
        )

    @property
    def history_turns(self) -> int:
        return _as_int(
            _setting(self.settings, "chat.history_turns", DEFAULT_CHAT_HISTORY_TURNS),
            DEFAULT_CHAT_HISTORY_TURNS,
        )

    @property
    def auto_extract(self) -> bool:
        return bool(_setting(self.settings, "memory.auto_extract", True))

    # -- 记忆 / 关系 ----------------------------------------------------
    def list_memories(self, character_id: str) -> Sequence[Any]:
        service = self.memory_service
        if service is None:
            return []
        lister = getattr(service, "list_memories", None)
        if not callable(lister):
            return []
        try:
            rows = lister(character_id)
        except Exception as exc:  # noqa: BLE001 - 降级
            _logger.warning("读取角色 %s 的记忆失败，跳过记忆注入：%s", character_id, exc)
            return []
        return list(rows or [])

    def relationship_state(self, character_id: str) -> Any:
        try:
            return _relationship_state(self.relationship_service, character_id, self.user_id)
        except Exception as exc:  # noqa: BLE001 - 降级
            _logger.warning("读取角色 %s 的关系失败，跳过关系注入：%s", character_id, exc)
            return None

    def build_system_content(
        self,
        character: Any,
        *,
        scene: str = "",
        extra_instructions: str = "",
    ) -> str:
        """编译完整 System Prompt 正文（人格 + 记忆 + 关系）。"""
        character_id = str(getattr(character, "id", "") or "")

        persona_text = ""
        if self.persona_compiler is not None:
            persona_text = _compile_persona(self.persona_compiler, character, character_id)
        if not persona_text:
            persona_text = build_system_prompt(
                character, scene=scene, extra_instructions=extra_instructions
            )

        sections = [persona_text.strip()]

        memory_section = build_memory_section(
            self.list_memories(character_id),
            max_items=self.max_items,
            budget_tokens=self.budget_tokens,
        )
        if memory_section:
            sections.append(memory_section)

        relationship_section = build_relationship_section(
            self.relationship_state(character_id)
        )
        if relationship_section:
            sections.append(relationship_section)

        return "\n\n".join(s for s in sections if s)
