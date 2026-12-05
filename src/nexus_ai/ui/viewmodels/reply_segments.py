"""把一条长回复拆成多条"连发"消息（像真人在聊天里连着发几句）。

设计取舍
--------
* 只在**明显偏长**的回复上拆（短回复拆开反而破坏语气）；
* 优先按空行/换行分块，再按句末标点切成句子，最后贪心装进每段上限；
* 段数有上限，超出的内容并进最后一段，避免"刷屏一串小气泡"；
* 纯函数、无 Qt 依赖，方便单测。
"""
from __future__ import annotations

import re

#: 句末标点（含英文）
_SENTENCE_END = "。！？!?…；;"
#: 句末标点后可能跟的收尾引号/括号
_TRAILING = "\"'”’）)】」』"
#: 硬换行也算一次停顿
_LINE_SPLIT = re.compile(r"\n+")


def _split_sentences(block: str) -> list[str]:
    """按中英文句末标点切句，保留标点。"""
    out: list[str] = []
    buf: list[str] = []
    for ch in block:
        buf.append(ch)
        if ch in _SENTENCE_END:
            out.append("".join(buf))
            buf = []
        elif ch in _TRAILING and out and not buf:
            out[-1] += ch
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return [s for s in (seg.strip() for seg in out) if s]


def _pack(sentences: list[str], max_chars: int) -> list[str]:
    """贪心把句子装进每段不超过 ``max_chars`` 的段里。"""
    packed: list[str] = []
    buf = ""
    for sentence in sentences:
        if not buf:
            buf = sentence
            continue
        if len(buf) + len(sentence) <= max_chars:
            buf += sentence
        else:
            packed.append(buf)
            buf = sentence
    if buf:
        packed.append(buf)
    # 单句超长（比如一段没有标点的英文）→ 按字符硬切
    final: list[str] = []
    for part in packed:
        while len(part) > max_chars:
            final.append(part[:max_chars])
            part = part[max_chars:]
        if part:
            final.append(part)
    return final


def split_reply(
    text: str,
    *,
    min_chars: int = 110,
    max_chars: int = 170,
    max_segments: int = 4,
) -> list[str]:
    """把回复拆成若干段；不需要拆时返回单元素列表（内容为原文）。

    规则：
    1. 全文短于 ``min_chars`` 不拆；
    2. 先按空行分块，块内再按句末标点切句；
    3. 贪心装段，每段 <= ``max_chars``；
    4. 段数超过 ``max_segments`` 时，把多余段并入最后一段。
    """
    body = (text or "").strip()
    if not body:
        return []
    if len(body) < min_chars:
        return [body]

    blocks = [b.strip() for b in re.split(r"\n\s*\n", body) if b.strip()]
    if len(blocks) <= 1:
        blocks = [ln.strip() for ln in _LINE_SPLIT.split(body) if ln.strip()]
    sentences: list[str] = []
    for block in blocks:
        sentences.extend(_split_sentences(block))
    if not sentences:
        sentences = [body]

    segments = _pack(sentences, max_chars)
    if len(segments) <= 1:
        return [body]
    if len(segments) > max_segments:
        head = segments[: max_segments - 1]
        tail = "".join(segments[max_segments - 1 :])
        segments = head + [tail]
    # 去掉拆分带来的空白差异：直接拼接应能还原原文（除换行/空白外）
    return [seg.strip() for seg in segments if seg.strip()] or [body]
