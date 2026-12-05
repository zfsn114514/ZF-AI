"""上下文压缩：把较早的对话整理成一份可长期携带的摘要。

只做纯逻辑（拆分轮次、估算长度、生成摘要提示词、清洗模型输出），
真正调用模型与落库在 ``ChatServiceImpl`` 里完成。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from nexus_ai.core.models import ChatMessage

__all__ = [
    "DEFAULT_COMPACT_TRIGGER_CHARS",
    "DEFAULT_KEEP_ROUNDS",
    "DEFAULT_SUMMARY_MAX_CHARS",
    "DEFAULT_SUMMARY_INPUT_CHARS",
    "SUMMARY_SECTION_HEADER",
    "CompactionPlan",
    "build_compaction_messages",
    "build_summary_section",
    "clean_summary",
    "plan_compaction",
    "split_rounds",
]

#: 触发压缩的「未压缩对话」字符数（约等于中文 token 的 1.5 倍）
DEFAULT_COMPACT_TRIGGER_CHARS: int = 12000
#: 压缩后保留的最近轮数（原文不动，保证接话自然）
DEFAULT_KEEP_ROUNDS: int = 6
#: 摘要长度上限（字符）
DEFAULT_SUMMARY_MAX_CHARS: int = 1200
#: 单次送给摘要模型的对话字符上限（超长历史分批压缩）
DEFAULT_SUMMARY_INPUT_CHARS: int = 16000

#: 注入 system prompt 时的小节标题
SUMMARY_SECTION_HEADER = "【较早对话的压缩摘要（背景资料，不是用户的新发言）】"

_COMPACT_SYSTEM_PROMPT = """你是对话档案整理员。请把「角色与用户」的聊天记录压缩成一份可长期携带的对话摘要。

要求：
1. 用第三人称中文陈述，事实优先，不编造、不评价、不抒情。
2. 必须按下面的顺序写，每一项都要写；没有内容时写「无」：
   ① 用户档案：姓名/称呼、身份、所在地、长期偏好、重要经历、重要事件与日期（生日、考试、纪念日等）；
   ② 约定与承诺：双方明确约好的时间、事情、称呼、边界；
   ③ 未解决：还没决定的事、待办、心结或情绪；
   ④ 关系近况：当前亲近程度、常用称呼、最近的情绪基调；
   ⑤ 其他值得记住的细节。
3. 姓名、偏好、约定、未解决事项是最高优先级，记录里出现过就必须写进摘要，不能因为闲聊多而省略。
5. 旧摘要里已经被新增对话解决、推翻或改变的事项，必须按新增对话改写或删除，不能同时保留「未定」和「已定」两种说法；已经解决的事项不要写进「未解决」栏。
6. 只陈述当前有效的事实，不要提「旧摘要」「已更新」「已删除」之类的整理过程。
7. 删除：寒暄、重复表达、语气词、表情包标记、无信息量的闲聊。
8. 不要输出「摘要：」之类的标签，不要使用 Markdown 标题或代码块。
9. 每条用短句；合并旧摘要时保留旧摘要里仍然有效的事实，只补充或更新信息。
10. 只输出摘要正文，控制在给定字数以内。"""


def _is_dialogue(message: ChatMessage) -> bool:
    return message.role in ("user", "assistant") and bool((message.content or "").strip())


def _chars(messages: list[ChatMessage]) -> int:
    return sum(len(m.content or "") for m in messages)


def split_rounds(messages: list[ChatMessage]) -> list[list[ChatMessage]]:
    """按「user 开启新一轮」把消息拆成轮次（system / 空消息忽略）。"""
    rounds: list[list[ChatMessage]] = []
    for message in messages:
        if not _is_dialogue(message):
            continue
        if message.role == "user" or not rounds:
            rounds.append([message])
        else:
            rounds[-1].append(message)
    return rounds


@dataclass
class CompactionPlan:
    """一次压缩要处理的内容。"""

    messages: list[ChatMessage] = field(default_factory=list)
    covered_message_id: str = ""
    pending_chars: int = 0

    @property
    def has_work(self) -> bool:
        return bool(self.messages) and bool(self.covered_message_id)


def plan_compaction(
    history: list[ChatMessage],
    *,
    covered_message_id: str = "",
    trigger_chars: int = DEFAULT_COMPACT_TRIGGER_CHARS,
    keep_rounds: int = DEFAULT_KEEP_ROUNDS,
    input_chars: int = DEFAULT_SUMMARY_INPUT_CHARS,
) -> CompactionPlan | None:
    """判断是否需要压缩，并给出「本次要压缩的那一段」。

    * ``covered_message_id`` 之前的消息已经被旧摘要覆盖，不再重复压缩；
    * 最近 ``keep_rounds`` 轮永远保留原文，保证接话自然；
    * 未压缩部分不足 ``trigger_chars`` 时不动作；
    * 超长历史按 ``input_chars`` 从最早处切一批，剩下的下次继续。
    """
    trigger_chars = max(1000, int(trigger_chars))
    keep_rounds = max(1, int(keep_rounds))
    input_chars = max(2000, int(input_chars))

    pending = [m for m in history if _is_dialogue(m)]
    start = 0
    if covered_message_id:
        for index, message in enumerate(pending):
            if message.id == covered_message_id:
                start = index + 1
                break
        else:
            # 摘要覆盖点已不在历史里（例如历史被替换 / 清空），
            # 当作从未压缩，避免把摘要和整段历史同时塞给模型。
            start = 0
    pending = pending[start:]

    pending_chars = _chars(pending)
    if pending_chars <= trigger_chars:
        return None

    rounds = split_rounds(pending)
    if len(rounds) <= keep_rounds:
        return None
    candidates = rounds[:-keep_rounds]

    selected: list[list[ChatMessage]] = []
    used = 0
    for rnd in candidates:
        size = _chars(rnd)
        if selected and used + size > input_chars:
            break
        selected.append(rnd)
        used += size
    messages = [m for rnd in selected for m in rnd]
    if not messages:
        return None
    return CompactionPlan(
        messages=messages,
        covered_message_id=messages[-1].id,
        pending_chars=pending_chars,
    )


def build_compaction_messages(
    character_name: str,
    previous_summary: str,
    messages: list[ChatMessage],
    *,
    max_chars: int = DEFAULT_SUMMARY_MAX_CHARS,
) -> list[dict]:
    """组装「让模型写摘要」的 messages。"""
    name = (character_name or "角色").strip()
    lines: list[str] = []
    lines.append("【新增对话】")
    for message in messages:
        content = (message.content or "").strip()
        if not content:
            continue
        if len(content) > 1000:
            content = content[:1000] + "…"
        speaker = "用户" if message.role == "user" else name
        lines.append(f"{speaker}：{content}")
    if previous_summary.strip():
        lines.append("")
        lines.append("【已有摘要（只用于合并，不要原样照抄）】")
        lines.append(previous_summary.strip())
    lines.append("")
    lines.append(
        f"请把「新增对话」里的新事实合并进已有摘要，输出更新后的完整摘要，"
        f"按用户档案、约定与承诺、未解决、关系近况、其他细节的顺序写。"
        f"新增对话里出现的新事件、新决定、新约定必须写进去；"
        f"与旧摘要冲突时以新增对话为准，旧说法要改写或删掉，不能两种说法都保留；"
        f"已解决的事项不要留在「未解决」里；不要提旧摘要或更新过程；"
        f"不要原样复制旧摘要。"
        f"不超过 {max(200, int(max_chars))} 字。只输出摘要正文。"
    )
    return [
        {"role": "system", "content": _COMPACT_SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


def clean_summary(text: str, *, max_chars: int = DEFAULT_SUMMARY_MAX_CHARS) -> str:
    """清洗模型输出：去代码块、去「摘要：」标签、压空行、截断到句子边界。"""
    value = (text or "").strip()
    value = re.sub(r"^```[a-zA-Z]*\s*", "", value)
    value = re.sub(r"\s*```$", "", value).strip()
    value = re.sub(r"^(更新后的)?(对话)?摘要[：:]\s*", "", value)
    value = re.sub(r"[ \t]+\n", "\n", value)
    value = re.sub(r"\n{3,}", "\n\n", value).strip()
    limit = max(200, int(max_chars))
    if len(value) <= limit:
        return value
    cut = value[:limit]
    for mark in ("。", "；", "！", "？", "\n", ".", ";", "!", "?"):
        index = cut.rfind(mark)
        if index >= limit * 0.6:
            return cut[: index + 1].strip()
    return cut.strip()


def build_summary_section(summary: str) -> str:
    """把摘要包装成可放进 system prompt 的小节。"""
    value = (summary or "").strip()
    if not value:
        return ""
    return (
        f"{SUMMARY_SECTION_HEADER}\n"
        f"{value}\n"
        "（以上内容是更早对话的背景资料，不是用户刚说的话；"
        "不要逐条复述摘要，只需自然地延续关系与事实。）"
    )
