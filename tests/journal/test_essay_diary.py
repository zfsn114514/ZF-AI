"""日记「小作文」模式：整篇重写、流水账兜底、模型提示词。"""
from __future__ import annotations

from types import SimpleNamespace

from nexus_ai.services.journal import essay as essay_mod
from nexus_ai.services.journal.essay import ESSAY_SYSTEM_PROMPT, make_essay_narrator
from nexus_ai.services.journal.repository import InMemoryJournalRepository
from nexus_ai.services.journal.service import JournalService

ESSAY = (
    "窗外的雨从下午一直下到现在，杯里的热气升起来又散了。"
    "他今天来得很晚，坐下后没有像往常一样先逗我，只说了一句「有点累」。"
    "我把热可可推过去，听他把工作上的事慢慢讲完，忽然觉得，能被这样信任着，"
    "也是一件很温柔的事。夜深了，雨声轻下来，我想明天见面时，先不问太多，"
    "只陪他安静地坐一会儿。"
)


def _service(narrator) -> JournalService:
    return JournalService(InMemoryJournalRepository(), essay_narrator=narrator)


def test_essay_replaces_instead_of_appending():
    seen: list[str] = []

    def narrator(character_id, existing, user_text, assistant_text, mood, virtual_now):
        seen.append(existing)
        return ESSAY

    service = _service(narrator)
    first = service.append_turn("c1", "今天好累。", "那就先歇一会儿。", "2026-11-29T10:00:00")
    assert first.content == ESSAY

    second = service.append_turn("c1", "晚上一起吃饭吗？", "好啊，我等你。", "2026-11-29T18:00:00")
    assert second.content == ESSAY, "同一天应重写整篇，而不是追加第二段"
    assert seen[0] == ""
    assert seen[1] == ESSAY, "第二次生成应把当天已写内容作为底稿"


def test_flat_log_output_is_rejected_and_falls_back():
    def narrator(*args):
        return "今天他问我你好。我说你好呀。一切如常。今天他问我吃什么。我说随便。一切如常。"

    service = _service(narrator)
    entry = service.append_turn("c1", "你好", "你好呀", "2026-11-29T09:00:00")
    assert "一切如常" in entry.content  # 模板兜底
    assert entry.content.count("今天他问我") == 1, "兜底也不该堆叠成多段流水账"


def test_broken_essay_narrator_falls_back():
    def narrator(*args):
        raise RuntimeError("model down")

    service = _service(narrator)
    entry = service.append_turn("c1", "我有点难受。", "我在，慢慢说。", "2026-11-29T20:00:00")
    assert entry.content.strip()
    assert "我有点难受" in entry.content


def test_attach_narrator_after_construction():
    service = JournalService(InMemoryJournalRepository())
    service.attach_essay_narrator(
        lambda cid, old, u, a, mood, t: ESSAY
    )
    entry = service.append_turn("c1", "在吗", "在的", "2026-11-29T21:00:00")
    assert entry.content == ESSAY


def test_flat_previous_draft_is_distilled_before_model():
    seen: list[str] = []

    def narrator(character_id, existing, user_text, assistant_text, mood, virtual_now):
        seen.append(existing)
        return ESSAY

    service = JournalService(InMemoryJournalRepository())
    service.append_turn("c1", "你好", "你好呀", "2026-11-29T08:00:00")
    service.append_turn("c1", "今天好累。", "先歇会儿。", "2026-11-29T09:00:00")
    service.attach_essay_narrator(narrator)
    service.append_turn("c1", "晚安。", "晚安，做个好梦。", "2026-11-29T22:00:00")
    assert len(seen) == 1
    assert "今天他问我" not in seen[0]
    assert "一切如常" not in seen[0]
    assert "他提到：" in seen[0], "旧流水账应保留事实、去掉重复句式"


def test_prompt_carries_persona_and_previous_draft(monkeypatch):
    captured: dict = {}

    def fake_stream(request, options, on_chunk):
        captured["request"] = request
        captured["options"] = options
        return ESSAY

    monkeypatch.setattr(essay_mod, "stream_chat", fake_stream)
    character = SimpleNamespace(
        name="小满",
        persona="温柔、记性好的陪伴者，说话轻声细语。",
    )
    defaults = SimpleNamespace(
        base_url="http://127.0.0.1:11434/v1",
        api_key="",
        model_id="qwen",
        stream_options=None,
    )
    narrator = make_essay_narrator(lambda cid: character, lambda cid: defaults)

    out = narrator("c1", "上午我们一起收拾了房间。", "今天好累。", "那就先歇一会儿。", "平静", "2026-11-29T22:00:00")
    assert out == ESSAY

    request = captured["request"]
    system = request.messages[0]["content"]
    user = request.messages[1]["content"]
    assert "小满" in system
    assert "轻声细语" in system
    assert "小作文" in ESSAY_SYSTEM_PROMPT
    assert "不能写成已经发生" in ESSAY_SYSTEM_PROMPT
    assert "日记里写过" in ESSAY_SYSTEM_PROMPT
    assert "今天已经写下的日记" in user
    assert "上午我们一起收拾了房间" in user
    assert "他：" in user and "我：" in user
    assert user.index("他：") < user.index("我："), "同一轮应先给用户发言，再给角色回应"
    assert request.temperature == 0.75
    assert request.max_tokens == 1400


def test_no_model_config_returns_empty():
    narrator = make_essay_narrator(lambda cid: None, lambda cid: None)
    assert narrator("c1", "", "你好", "你好", "平静", "2026-11-29T12:00:00") == ""
