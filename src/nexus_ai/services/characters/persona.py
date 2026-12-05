"""结构化人格与 System Prompt 编译器。

为什么需要它
------------
V0.1 的角色只有一句自由文本 ``persona``，直接塞进 System Prompt。真实角色需要
**结构化人格 + 运行时上下文**：身份、背景、说话风格、在意的事、禁忌、小习惯，
再叠加记忆、关系、虚拟时间，编译成一段稳定可复现的 System Prompt。

设计约束
--------
1. **区块顺序固定**（下游与测试依赖）：身份与背景 → 说话风格 → 记忆 →
   对用户的关系与态度 → 当前情境 → 输出约束。永远输出 6 个区块，
   即使某区块没有内容也保留标题（结构稳定，便于 UI 展示与回归测试）。
2. **记忆超预算时从最不重要的开始丢弃**，而不是把字符串截断——半句记忆会
   让角色说出畸形的事实。实现上按重要性降序取**能放下的最长前缀**。
3. **禁忌必须编译成负向约束**（"绝不主动提及 X"），正向表述会被模型误解成
   "可以谈论"。
4. **结果稳定可复现**：同样的上下文编译两次结果完全一致（不读系统时间、
   不含随机数），便于测试与回归对比。
5. **人格与供应商解耦**：本模块不出现任何模型名、Provider 信息或 SDK 类型
   （ADR-01）。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from nexus_ai.core.models import Character, PersonaSpec, PromptContext

__all__ = [
    "PersonaSpec",
    "PromptContext",
    "PersonaCompiler",
    "create_persona_compiler",
    "estimate_tokens",
    "MEMORY_KIND_LABELS",
]

#: 记忆类型 → 提示词中的中文标记（记忆区块每行一条，带类型标记）
MEMORY_KIND_LABELS: dict[str, str] = {
    "fact": "事实",
    "preference": "偏好",
    "event": "事件",
    "relationship": "关系",
}

#: 区块标题（顺序即编译顺序）
SECTION_IDENTITY = "身份与背景"
SECTION_STYLE = "说话风格"
SECTION_MEMORY = "记忆"
SECTION_RELATIONSHIP = "对用户的态度"
SECTION_CONTEXT = "当前情境"
SECTION_CONSTRAINTS = "输出约束"

#: CJK 字符范围（用于 token 估算）
_CJK_RE = re.compile(
    r"[㐀-䶿一-鿿豈-﫿぀-ヿ]"
)
#: 英文/数字有效字符（用于 token 估算）
_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


def estimate_tokens(text: str) -> int:
    """估算 token 数：**中文 1 字 ≈ 1 token**，英文/数字按 4 字符 ≈ 1 token。

    这是预算用的粗估，不追求与具体 tokenizer 完全一致；只要**稳定**即可，
    这样同一份提示词每次编译的预算判断一致。
    """
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    alnum = len(_ALNUM_RE.findall(text))
    return cjk + math.ceil(alnum / 4)


@dataclass(frozen=True)
class _Section:
    """一个编译区块。"""

    title: str
    lines: tuple[str, ...] = ()
    fallback: str = ""


class PersonaCompiler:
    """把结构化人格 + 记忆 + 关系编译成 System Prompt。

    编译器**无状态**：同一个实例可安全复用，编译结果只取决于入参。
    """

    #: 默认记忆区块的 token 预算
    DEFAULT_MAX_TOKENS = 1200

    def __init__(self, *, default_max_tokens: int = DEFAULT_MAX_TOKENS) -> None:
        self._default_max_tokens = default_max_tokens

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def compile(
        self, ctx: "PromptContext | Character", *, max_tokens: int | None = None
    ) -> str:
        """编译 System Prompt。

        :param ctx: 运行时上下文；也可直接给角色档案（``Character``）——
            此时人格从角色的 ``persona`` 字段解析，记忆与关系留空。
        :param max_tokens: **记忆区块**的 token 预算（超预算时从最不重要的
            记忆开始整条丢弃，不做字符串截断）。None 时用实例默认值。
        :return: 稳定可复现的提示词文本（固定 6 个区块）。
        """
        budget = self._default_max_tokens if max_tokens is None else int(max_tokens)
        sections = self._build_sections(self._as_context(ctx), max_tokens=budget)
        return "\n\n".join(
            f"【{section.title}】\n{self._render(section.lines)}" for section in sections
        )

    def estimate_tokens(self, text: str) -> int:
        """估算 token 数（中文 1 字 ≈ 1 token）。"""
        return estimate_tokens(text)

    # ------------------------------------------------------------------
    # 编译实现
    # ------------------------------------------------------------------
    @staticmethod
    def _as_context(ctx: "PromptContext | Character") -> PromptContext:
        """把角色档案补成最小可编译的上下文（人格取自 ``persona`` 字段）。"""
        if isinstance(ctx, PromptContext):
            return ctx
        persona_text = str(getattr(ctx, "persona", "") or "")
        persona = PersonaSpec.from_text(persona_text) if persona_text else PersonaSpec()
        return PromptContext(character=ctx, persona=persona)

    def _build_sections(
        self, ctx: PromptContext, *, max_tokens: int
    ) -> list[_Section]:
        """构造 6 个区块；记忆按剩余预算裁剪。"""
        identity = self._section_identity(ctx)
        style = self._section_style(ctx)
        relationship = self._section_relationship(ctx)
        context = self._section_context(ctx)
        constraints = self._section_constraints(ctx)

        # 固定区块（身份/风格/关系/情境/约束）永远保留；
        # ``max_tokens`` 是**记忆区块**的预算——放不下的记忆从最不重要的丢弃。
        memory = self._section_memory(
            self._fit_memories(ctx.memories, budget=max(0, int(max_tokens)))
        )

        # 固定顺序：身份 → 风格 → 记忆 → 关系 → 情境 → 约束
        return [identity, style, memory, relationship, context, constraints]

    @staticmethod
    def _render(lines: Sequence[str]) -> str:
        return "\n".join(lines)

    # -- 区块 1：身份与背景 ----------------------------------------------
    def _section_identity(self, ctx: PromptContext) -> _Section:
        persona = ctx.persona
        name = getattr(ctx.character, "name", "") or "角色"
        lines: list[str] = [f"你是{name}。"]
        if persona.identity:
            lines.append(persona.identity)
        if persona.background:
            lines.append(persona.background)
        if not persona.identity and not persona.background:
            lines.append("（未设定具体身份与背景，请依据聊天保持一致的人格。）")
        return _Section(SECTION_IDENTITY, tuple(lines))

    # -- 区块 2：说话风格（含"不要做"的边界）------------------------------
    def _section_style(self, ctx: PromptContext) -> _Section:
        persona = ctx.persona
        lines: list[str] = []
        if persona.speech_style:
            lines.append(f"说话风格：{persona.speech_style}")
        else:
            lines.append("说话风格：（未指定，请保持自然、贴合角色的语气。）")
        if persona.values:
            lines.append("你在意：" + "；".join(persona.values) + "。")
        if persona.quirks:
            lines.append("你的小习惯：" + "；".join(persona.quirks) + "。")
        # 禁忌 → 明确的负向约束
        if persona.taboos:
            lines.append(
                "绝不主动提及以下话题，也不要主动追问："
                + "、".join(persona.taboos)
                + "。若用户主动提起，简短带过并转移话题。"
            )
        return _Section(SECTION_STYLE, tuple(lines))

    # -- 区块 3：记忆（按重要性降序，每条一行，带类型标记）-----------------
    def _fit_memories(self, memories: Iterable[Any], *, budget: int) -> list[str]:
        """挑选能放进预算的记忆行。

        规则：按重要性降序取**最长可容纳前缀**——放不下的那条及其之后的
        （更不重要的）全部丢弃，而不是把字符串截断成半句。
        """
        ordered = sorted(
            (m for m in memories if self._memory_content(m)),
            key=lambda m: (
                -self._memory_importance(m),
                str(self._memory_created_at(m)),
                str(self._memory_id(m)),
            ),
        )
        lines: list[str] = []
        used = 0
        for memory in ordered:
            content = self._memory_content(memory)
            kind = self._memory_kind(memory)
            label = MEMORY_KIND_LABELS.get(kind, "事实")
            line = f"- [{label}] {content}"
            cost = estimate_tokens(line)
            if used + cost > budget:
                break  # 从最不重要的开始丢弃（含当前这条）
            lines.append(line)
            used += cost
        return lines

    def _section_memory(self, lines: list[str]) -> _Section:
        if lines:
            return _Section(SECTION_MEMORY, tuple(lines))
        return _Section(SECTION_MEMORY, ("（暂无需要记住的事。）",))

    # -- 区块 4：对用户的关系与态度 ----------------------------------------
    def _section_relationship(self, ctx: PromptContext) -> _Section:
        description = describe_relationship(ctx.relationship)
        nickname = ctx.user_nickname or "你"
        lines = [description, f"你称呼对方为「{nickname}」。"]
        return _Section(SECTION_RELATIONSHIP, tuple(lines))

    # -- 区块 5：当前情境 --------------------------------------------------
    def _section_context(self, ctx: PromptContext) -> _Section:
        lines: list[str] = []
        if ctx.virtual_now:
            lines.append(f"当前时间：{ctx.virtual_now}")
        else:
            lines.append("当前时间：（未提供）")
        lines.append("请记住自己是角色本人，不要以助手或旁观者的口吻说话。")
        return _Section(SECTION_CONTEXT, tuple(lines))

    # -- 区块 6：输出约束 --------------------------------------------------
    def _section_constraints(self, ctx: PromptContext) -> _Section:
        lines = [
            "每次回复控制在 3-5 句以内，不要长篇大论。",
            "始终使用中文回复。",
            "绝不自称 AI、模型、程序或助手，也不要提及这些概念。",
            "保持人格一致，不要突然变成通用助手。",
        ]
        return _Section(SECTION_CONSTRAINTS, tuple(lines))

    # -- 记忆字段读取（鸭子类型，兼容 dict 与 dataclass）------------------
    @staticmethod
    def _memory_field(memory: Any, name: str, default: Any = "") -> Any:
        if isinstance(memory, dict):
            return memory.get(name, default)
        return getattr(memory, name, default)

    @classmethod
    def _memory_content(cls, memory: Any) -> str:
        value = cls._memory_field(memory, "content", "")
        return value.strip() if isinstance(value, str) else ""

    @classmethod
    def _memory_importance(cls, memory: Any) -> float:
        try:
            return float(cls._memory_field(memory, "importance", 0.5))
        except (TypeError, ValueError):
            return 0.5

    @classmethod
    def _memory_kind(cls, memory: Any) -> str:
        value = cls._memory_field(memory, "kind", "fact")
        return value if isinstance(value, str) and value else "fact"

    @classmethod
    def _memory_created_at(cls, memory: Any) -> str:
        value = cls._memory_field(memory, "created_at", "")
        return value if isinstance(value, str) else ""

    @classmethod
    def _memory_id(cls, memory: Any) -> str:
        value = cls._memory_field(memory, "id", "")
        return value if isinstance(value, str) else ""


def create_persona_compiler(*, default_max_tokens: int = 1200) -> PersonaCompiler:
    """零参工厂，供 ``runtime.registry`` 与 ``bootstrap`` 探测。

    编译器**无状态**，每次装配新建一个实例即可。
    """
    return PersonaCompiler(default_max_tokens=default_max_tokens)


def describe_relationship(relationship: Any | None) -> str:
    """把关系状态映射成一句自然语言（供提示词使用）。

    ``relationship`` 需带 ``affinity`` / ``trust`` / ``stage`` 属性
    （``None`` 表示关系尚未建立）。
    """
    if relationship is None:
        return "你和用户的关系尚未建立，保持礼貌与友善。"

    def _num(name: str, default: float) -> float:
        try:
            return float(getattr(relationship, name, default))
        except (TypeError, ValueError):
            return default

    affinity = _num("affinity", 0.0)
    trust = _num("trust", 0.5)
    stage = str(getattr(relationship, "stage", "stranger") or "stranger")

    if affinity >= 0.8 and trust >= 0.7:
        base = "你和用户极其亲近，彼此几乎无话不谈，可以吐露心事。"
    elif affinity > 0.7 and stage in ("close", "intimate"):
        base = "你和用户已经相当熟悉，语气可以随意亲昵。"
    elif affinity >= 0.5:
        base = "你和用户是熟人，聊天轻松自然，可以开点玩笑。"
    elif affinity >= 0.2:
        base = "你和用户是朋友关系，会关心对方的状态。"
    elif affinity >= -0.1:
        base = "你和用户只是点头之交，礼貌而克制。"
    else:
        base = "你和用户关系疏远，保持距离与礼貌，不主动靠近。"

    if trust >= 0.7:
        base += "你信任对方，可以适度谈及自己的心事。"
    elif trust < 0.3:
        base += "你还没完全信任对方，涉及隐私的话题要谨慎回答。"
    return base
