"""上下文压缩：拆分、覆盖点、摘要提示词、服务端落库与注入。"""
from __future__ import annotations

from types import SimpleNamespace

from nexus_ai.core.models import ChatMessage
from nexus_ai.services.chat.compaction import (
    build_compaction_messages,
    build_summary_section,
    clean_summary,
    plan_compaction,
)
from nexus_ai.services.chat.repository import InMemoryChatRepository
from nexus_ai.services.chat.service import (
    ChatRequestDefaults,
    ChatServiceImpl,
    _GenerationTask,
    _history_after_covered,
)

import nexus_ai.services.chat.service as service_mod


def _msg(index: int, role: str = "user", size: int = 400) -> ChatMessage:
    return ChatMessage(id=f"m{index}", role=role, content=f"消息{index}" + "啊" * size)


def _rounds(count: int, size: int = 300) -> list[ChatMessage]:
    out: list[ChatMessage] = []
    for i in range(count):
        out.append(_msg(i, "user" if i % 2 == 0 else "assistant", size))
    return out


class _Settings:
    def __init__(self, **values) -> None:
        self._values = dict(values)

    def get(self, key, default=None):
        return self._values.get(key, default)

    def set(self, key, value):
        self._values[key] = value


# ---------------------------------------------------------------------------
# 纯逻辑
# ---------------------------------------------------------------------------
def test_plan_skips_short_history():
    assert plan_compaction(_rounds(4, 100), trigger_chars=1000, keep_rounds=2) is None


def test_plan_keeps_recent_rounds_and_marks_cover():
    history = _rounds(20, 200)
    plan = plan_compaction(history, trigger_chars=2000, keep_rounds=2, input_chars=16000)
    assert plan is not None
    # 20 条 = 10 轮，保留最近 2 轮（4 条），压缩前 16 条
    assert len(plan.messages) == 16
    assert plan.messages[-1].id == "m15"
    assert plan.covered_message_id == "m15"
    assert plan.pending_chars > 2000


def test_plan_respects_covered_marker():
    history = _rounds(20, 200)
    plan = plan_compaction(
        history, covered_message_id="m3", trigger_chars=1500, keep_rounds=2
    )
    assert plan is not None
    assert all(m.id not in {"m0", "m1", "m2", "m3"} for m in plan.messages)


def test_plan_batches_huge_history():
    history = _rounds(80, 500)
    plan = plan_compaction(history, trigger_chars=2000, keep_rounds=2, input_chars=5000)
    assert plan is not None
    assert 5000 - 1000 <= plan.pending_chars
    # 单批不超过输入预算（每轮 1000 字符，最多 5 轮）
    assert len(plan.messages) <= 10


def test_compaction_prompt_includes_previous_and_transcript():
    messages = build_compaction_messages(
        "小满", "用户喜欢热可可。", [_msg(1, "user", 20), _msg(2, "assistant", 20)], max_chars=400
    )
    assert "已有摘要" in messages[1]["content"]
    assert "用户喜欢热可可。" in messages[1]["content"]
    assert "小满：" in messages[1]["content"]
    assert "400 字" in messages[1]["content"]


def test_clean_summary_strips_labels_and_truncates():
    assert clean_summary("```\n摘要：用户喜欢猫。\n```", max_chars=400) == "用户喜欢猫。"
    long = "要点一。要点二。要点三。"
    assert len(clean_summary(long * 100, max_chars=200)) <= 200


def test_summary_section_marks_background():
    section = build_summary_section("用户叫阿澈，喜欢雨天。")
    assert "摘要" in section and "不是用户刚说的话" in section
    assert build_summary_section("") == ""


def test_history_after_covered():
    history = _rounds(6, 10)
    assert [m.id for m in _history_after_covered(history, "m2")] == ["m3", "m4", "m5"]
    assert _history_after_covered(history, "missing") == history


# ---------------------------------------------------------------------------
# 服务端：生成摘要与落库
# ---------------------------------------------------------------------------
def _service(settings: _Settings) -> ChatServiceImpl:
    repo = InMemoryChatRepository()
    repo._store["c1"] = _rounds(60, 400)  # noqa: SLF001 - 测试直接铺历史
    character = SimpleNamespace(
        name="小满", model_id="m1", greeting="", persona="温柔", tags=[]
    )
    return ChatServiceImpl(
        repo,
        character_provider=lambda cid: character,
        defaults=ChatRequestDefaults(base_url="http://127.0.0.1:1/v1", model_id="m1"),
        settings=settings,
    )


def test_compact_context_saves_summary_and_advances_cover(monkeypatch):
    captured: list[list[dict]] = []

    def fake_stream(request, options, on_chunk, cancel_check=None):
        captured.append(request.messages)
        return "用户最近在准备考试；角色答应陪他复习。"

    monkeypatch.setattr(service_mod, "stream_chat", fake_stream)
    service = _service(_Settings(**{
        "chat.context_compress": True,
        "chat.context_compact_chars": 2000,
        "chat.context_keep_rounds": 2,
        "chat.context_summary_chars": 500,
    }))
    summary = service.compact_context("c1", force=True)
    assert summary.startswith("用户最近")
    stored = service.get_history("c1")  # 历史不受影响
    assert len(stored) == 60
    saved = service._repo.load_context_summary("c1")  # noqa: SLF001
    assert saved["text"] == summary
    assert saved["covered_count"] > 0
    assert saved["covered_message_id"].startswith("m")

    # 第二次：带着已有摘要继续压缩后一段
    service.compact_context("c1", force=True)
    assert len(captured) >= 2
    assert "用户最近在准备考试" in captured[1][1]["content"]


def test_compact_context_ignored_when_disabled(monkeypatch):
    called = []
    monkeypatch.setattr(
        service_mod, "stream_chat", lambda *a, **k: called.append(1) or "摘要"
    )
    service = _service(_Settings(**{"chat.context_compress": False}))
    assert service.compact_context("c1") == ""
    assert called == []


def test_clear_history_clears_summary(monkeypatch):
    monkeypatch.setattr(service_mod, "stream_chat", lambda *a, **k: "摘要内容")
    service = _service(_Settings(**{"chat.context_compact_chars": 1000, "chat.context_keep_rounds": 2}))
    service.compact_context("c1", force=True)
    assert service._repo.load_context_summary("c1") is not None  # noqa: SLF001
    service.clear_history("c1")
    assert service._repo.load_context_summary("c1") is None  # noqa: SLF001


def test_generation_injects_summary_and_trims_covered(monkeypatch):
    monkeypatch.setattr(service_mod, "stream_chat", lambda *a, **k: "好的")
    service = _service(_Settings(**{"chat.context_compact_chars": 99999}))
    history = _rounds(6, 10)
    service._repo._store["c1"] = list(history)  # noqa: SLF001
    service._save_context_summary(
        "c1", text="用户怕黑，角色答应晚上陪聊。", covered_message_id="m1", covered_count=2
    )

    captured: dict[str, object] = {}
    real_build = service_mod.build_chat_payload_messages

    def fake_build(character, hist, text, **kwargs):
        captured["history"] = [m.id for m in hist]
        captured["system"] = kwargs.get("system_content", "")
        return real_build(character, hist, text, **kwargs)

    monkeypatch.setattr(service_mod, "build_chat_payload_messages", fake_build)

    task = _GenerationTask("g1", "c1", persist_history=False)
    assistant = ChatMessage(id="a1", role="assistant", content="", streaming=True)
    chunks: list[str] = []
    service._run_generation(  # noqa: SLF001
        task,
        assistant,
        list(history),
        "在吗",
        chunks.append,
        lambda msg: None,
        lambda err: None,
    )
    assert "用户怕黑" in str(captured["system"])
    assert "【较早对话的压缩摘要" in str(captured["system"])
    # m0/m1 已被摘要覆盖，payload 里只剩 m2 之后 + 新消息
    assert captured["history"] == ["m2", "m3", "m4", "m5"]
