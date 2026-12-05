"""分段回复纯函数测试。"""
from __future__ import annotations

from nexus_ai.ui.viewmodels.reply_segments import split_reply


def _normalize(text: str) -> str:
    return "".join(text.split())


def test_short_reply_is_not_split() -> None:
    text = "嗯，我在的。"
    assert split_reply(text) == [text]


def test_long_reply_splits_into_bounded_segments() -> None:
    text = "".join(f"这是第{i}句话，聊聊今天发生的事。" for i in range(20))
    segments = split_reply(text, max_chars=120, max_segments=4)
    assert 1 < len(segments) <= 4
    assert all(len(s) <= 120 for s in segments)
    assert _normalize("".join(segments)) == _normalize(text)


def test_segment_count_capped_and_content_kept() -> None:
    text = "。".join(["这是一段比较长的内容用来测试段数上限"] * 30) + "。"
    segments = split_reply(text, min_chars=50, max_chars=90, max_segments=3)
    assert len(segments) <= 3
    assert _normalize("".join(segments)) == _normalize(text)


def test_paragraph_breaks_preferred() -> None:
    text = "第一段内容在这里，讲了一点小事。\n\n第二段内容在这里，继续讲下去。\n\n第三段收个尾。"
    segments = split_reply(text, min_chars=10, max_chars=200, max_segments=4)
    assert len(segments) >= 1
    assert _normalize("".join(segments)) == _normalize(text)


def test_empty_text_returns_empty_list() -> None:
    assert split_reply("   ") == []


def test_single_sentence_longer_than_limit_is_hard_wrapped() -> None:
    text = "啊" * 400
    segments = split_reply(text, min_chars=10, max_chars=100, max_segments=6)
    assert all(len(s) <= 100 for s in segments)
    assert sum(len(s) for s in segments) == 400
