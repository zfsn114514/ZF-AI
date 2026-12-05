"""MessageRepository：追加、批量、分页（含 1000 条 <50ms 性能基准）。"""
from __future__ import annotations

import sqlite3
import time

import pytest

from nexus_ai.db.types import ChatMessage


def make_message(role: str = "user", content: str = "hello", **kwargs) -> ChatMessage:
    return ChatMessage(id="", role=role, content=content, **kwargs)  # type: ignore[arg-type]


def test_append_assigns_id_and_roundtrips(db, character) -> None:
    stored = db.messages.append("char-1", make_message(content="你好"))
    assert stored.id
    fetched = db.messages.list_by_character("char-1")
    assert [m.content for m in fetched] == ["你好"]
    assert fetched[0].role == "user"


def test_append_batch_is_single_transaction(db, character) -> None:
    batch = [make_message(role="user", content=f"消息{i}") for i in range(50)]
    stored = db.messages.append_batch("char-1", batch)
    assert len(stored) == 50
    assert all(m.id for m in stored)
    assert db.messages.count("char-1") == 50


def test_append_to_missing_character_fails_fk(db) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.messages.append("ghost", make_message())


def test_invalid_role_rejected_by_check(db, character) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.messages.append("char-1", make_message(role="robot"))


def test_metadata_roundtrip_lossless(db, character) -> None:
    source = ChatMessage(
        id="", role="assistant", content="生成中",
        streaming=True, timestamp="09:41", error="",
    )
    stored = db.messages.append("char-1", source)
    fetched = db.messages.list_by_character("char-1")[0]
    assert fetched.streaming is True
    assert fetched.timestamp == "09:41"
    assert fetched.error == ""
    assert fetched.id == stored.id


def test_pagination_ordering_and_offset(db, character) -> None:
    db.messages.append_batch(
        "char-1", [make_message(content=f"m{i}") for i in range(10)]
    )
    page1 = db.messages.list_by_character("char-1", limit=4, offset=0)
    page2 = db.messages.list_by_character("char-1", limit=4, offset=4)
    assert [m.content for m in page1] == ["m0", "m1", "m2", "m3"]  # 升序
    assert [m.content for m in page2] == ["m4", "m5", "m6", "m7"]
    assert page2[-1].id != page1[-1].id


def test_pagination_validates_arguments(db, character) -> None:
    with pytest.raises(ValueError):
        db.messages.list_by_character("char-1", limit=-1)
    with pytest.raises(ValueError):
        db.messages.list_by_character("char-1", offset=-1)


def test_1000_messages_paged_read_under_50ms(db, character) -> None:
    """验收标准：1000 条消息分页读取 <50ms（每页 50 条）。"""
    db.messages.append_batch(
        "char-1", [make_message(content=f"n{i}") for i in range(1000)]
    )
    assert db.messages.count("char-1") == 1000

    worst = 0.0
    for page in range(20):
        start = time.perf_counter()
        rows = db.messages.list_by_character("char-1", limit=50, offset=page * 50)
        elapsed_ms = (time.perf_counter() - start) * 1000
        worst = max(worst, elapsed_ms)
        assert len(rows) == 50
    print(f"\n[perf] 1000 条消息 20 页分页读取，最慢页 {worst:.2f}ms（基准 <50ms）")
    assert worst < 50.0, f"分页读取最慢页 {worst:.2f}ms 超过 50ms 基准"


def test_delete_for_character_clears_history(db, character) -> None:
    db.messages.append_batch(
        "char-1", [make_message(content=f"x{i}") for i in range(5)]
    )
    db.messages.delete_for_character("char-1")
    assert db.messages.count("char-1") == 0


def test_protocol_satisfied(db) -> None:
    from nexus_ai.db.repositories import MessageRepositoryProtocol

    assert isinstance(db.messages, MessageRepositoryProtocol)
