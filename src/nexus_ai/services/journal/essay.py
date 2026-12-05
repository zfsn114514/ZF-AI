"""模型驱动的「整篇日记」叙述器：把当天对话写成一篇小作文。

日记不是聊天记录的回放。这里只负责生成正文，持久化与降级由
:class:`~nexus_ai.services.journal.service.JournalService` 处理。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable

from nexus_ai.services.chat.client import StreamOptions, StreamRequest, stream_chat

_logger = logging.getLogger(__name__)

__all__ = ["make_essay_narrator", "ESSAY_SYSTEM_PROMPT"]

ESSAY_SYSTEM_PROMPT = """你是{name}，正在写今天的日记。日记只给你自己看，用第一人称「我」。

请把它写成一篇小作文 / 随笔，而不是聊天记录：
1. 从今天的一个画面、一句话或一个念头自然开头，带出发生了什么；不要逐条罗列对话。
2. 写清自己的感受和变化：当时怎么想、怎么回应、现在回头看是什么心情。
3. 可以引用一两句对话，但不要复述整段聊天；禁止「今天他问我……我说……」这种流水账，也不要每段都用同一个句式开头。
4. 只写确实发生过的事，不编造；不确定的细节宁可不写。
5. 语气、用词、称呼要符合角色人设：{persona}；称呼对方为「他」，不要写成「对方」。
6. 写成 2~4 个自然段，300~600 字；不要标题、不要「日记：」、不要分点、不要 Markdown。
7. 如果给了「今天已经写下的日记」，把它当底稿：保留仍然有效的内容，把新对话融进去，重写成完整的一篇，不要简单拼接。底稿可能是重复的流水账，只提取事实，不要照抄句式，也不要统计「问了几次」。
8. 只写【今天新发生的对话】里明确出现的事实。计划只能写成计划，不能写成已经发生；天气、环境、动作细节没有出现就不要为了文采补出来。
9. 分清谁做了什么：对方做的事不要写成我做的，我说的话不要写成对方说的；每条「他：」都是对方说的，「我：」才是我说的。
10. 不要写没有出现在对话里的天气、光线、猫、树叶、街景；环境描写最多一句，只能用对话里出现过的元素。
11. 不要提「日记里写过」「刚才写下的」「底稿」这类写作过程，也不要对读者说「你」；直接写今天发生的事，统一称呼对方为「他」。"""


def _clip(text: str, limit: int, *, keep_tail: bool = True) -> str:
    value = (text or "").strip()
    if len(value) <= limit:
        return value
    return ("……" + value[-limit:]) if keep_tail else (value[:limit] + "……")


def _split_sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[；;]", text or "") if part.strip()]


def _paired_transcript(user_text: str, assistant_text: str, *, max_turns: int = 8) -> str:
    """把聚合后的「用户话 / 角色话」按轮次配对，模型更容易分清谁说了什么。"""
    users = _split_sentences(user_text)
    replies = _split_sentences(assistant_text)
    lines: list[str] = []
    for index in range(min(max(len(users), len(replies)), max_turns)):
        if index < len(users):
            lines.append(f"他：{_clip(users[index], 500)}")
        if index < len(replies):
            lines.append(f"我：{_clip(replies[index], 500)}")
    return "\n".join(lines)


def _text_of(obj: Any, field: str, default: str = "") -> str:
    if isinstance(obj, dict):
        return str(obj.get(field) or default)
    return str(getattr(obj, field, default) or default)


def make_essay_narrator(
    character_provider: Callable[[str], Any | None],
    defaults_resolver: Callable[[str], Any | None],
    *,
    max_content_chars: int = 700,
) -> Callable[[str, str, str, str, str, str], str]:
    """构造 ``JournalService.append_turn`` 可用的整篇日记叙述器。"""

    def _narrate(
        character_id: str,
        existing: str,
        user_text: str,
        assistant_text: str,
        mood: str,
        virtual_now: str,
    ) -> str:
        try:
            character = character_provider(character_id)
        except Exception as exc:  # noqa: BLE001
            _logger.debug("日记生成读取角色失败：%s", exc)
            return ""
        if character is None:
            return ""
        try:
            defaults = defaults_resolver(character_id)
        except Exception as exc:  # noqa: BLE001
            _logger.debug("日记生成解析模型失败：%s", exc)
            return ""
        if defaults is None or not _text_of(defaults, "base_url"):
            return ""

        name = _text_of(character, "name", "角色")
        persona = _clip(_text_of(character, "persona"), 500, keep_tail=False)
        date = (virtual_now or "")[:10] or "今天"

        transcript = _paired_transcript(user_text, assistant_text)
        if not transcript:
            return ""

        existing_text = _clip(existing, 1800)
        clock = (virtual_now or "")[11:16]
        user_content = (
            f"今天是 {date}。"
            + (f"现在是今天晚上 {clock}。" if clock else "")
            + f"现在的心情：{mood or '平静'}。\n\n"
            + (f"【今天已经写下的日记】\n{existing_text}\n\n" if existing_text else "")
            + f"【今天新发生的对话】\n{transcript}\n\n"
            + f"请把今天写成一篇完整的小作文，不超过 {max_content_chars} 字，只输出正文。"
        )
        request = StreamRequest(
            base_url=_text_of(defaults, "base_url"),
            api_key=_text_of(defaults, "api_key"),
            model_id=_text_of(defaults, "model_id"),
            messages=[
                {
                    "role": "system",
                    "content": ESSAY_SYSTEM_PROMPT.format(name=name, persona=persona),
                },
                {"role": "user", "content": user_content},
            ],
            temperature=0.75,
            top_p=0.9,
            max_tokens=1400,
            deep_thinking=False,
            thinking_effort="low",
        )
        options = getattr(defaults, "stream_options", None) or StreamOptions()
        return stream_chat(request, options, lambda _chunk: None)

    return _narrate
