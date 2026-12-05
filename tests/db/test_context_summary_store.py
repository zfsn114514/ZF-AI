"""上下文摘要的 SQLite 持久化（独立于迁移版本，按需建表）。"""
from __future__ import annotations

from nexus_ai.runtime.adapters import SqliteChatRepositoryAdapter


def _adapter(db):
    return SqliteChatRepositoryAdapter(db.messages, db.connections)


def test_summary_roundtrip_survives_new_adapter(db):
    first = _adapter(db)
    assert first.load_context_summary("c1") is None
    first.save_context_summary(
        "c1",
        text="用户喜欢雨天。",
        covered_message_id="m9",
        covered_count=9,
    )
    assert first.load_context_summary("c1") == {
        "text": "用户喜欢雨天。",
        "covered_message_id": "m9",
        "covered_count": 9,
    }

    # 新适配器 = 新进程/新会话，数据必须在
    second = _adapter(db)
    saved = second.load_context_summary("c1")
    assert saved["text"] == "用户喜欢雨天。"
    assert saved["covered_count"] == 9


def test_clear_history_removes_summary(db):
    adapter = _adapter(db)
    adapter.save_context_summary(
        "c1", text="旧摘要", covered_message_id="m1", covered_count=1
    )
    adapter.clear("c1")
    assert adapter.load_context_summary("c1") is None


def test_summary_isolated_per_character(db):
    adapter = _adapter(db)
    adapter.save_context_summary("a", text="A", covered_message_id="x", covered_count=1)
    adapter.save_context_summary("b", text="B", covered_message_id="y", covered_count=2)
    assert adapter.load_context_summary("a")["text"] == "A"
    assert adapter.load_context_summary("b")["text"] == "B"
