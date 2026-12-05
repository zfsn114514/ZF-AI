"""事务边界测试：角色 + 开场白消息原子保存。"""
from __future__ import annotations

import sqlite3

from nexus_ai.db.types import Character, ChatMessage, ProviderConfig


def test_save_character_and_greeting_is_atomic(db) -> None:
    with db.transaction():
        saved = db.characters.save(Character(id="c1", name="Alice"))
        db.messages.append(
            "c1",
            ChatMessage(id="", role="assistant", content="你好，我是 Alice！"),
        )
    assert db.characters.get("c1") is not None
    assert db.messages.count("c1") == 1


def test_rollback_on_invalid_message_keeps_db_clean(db) -> None:
    try:
        with db.transaction():
            db.characters.save(Character(id="c2", name="Bob"))
            db.messages.append(
                "c2",
                ChatMessage(id="", role="not-a-role", content="非法角色"),
            )
    except sqlite3.IntegrityError:
        pass
    else:  # pragma: no cover
        raise AssertionError("非法 role 应触发完整性错误")
    # 原子回滚：角色与消息都不应存在
    assert db.characters.get("c2") is None
    assert db.messages.count("c2") == 0
    assert db.characters.list() == []


def test_nested_repo_writes_join_outer_transaction(db) -> None:
    with db.transaction():
        db.characters.save(Character(id="c3", name="Cara"))
        db.settings.set("counter", 1)
        db.settings.set("counter", 2)
        db.providers.save(ProviderConfig(id="p9", name="P"))
    assert db.settings.get("counter") == 2
    assert db.providers.get("p9") is not None


def test_exception_after_multiple_writes_rolls_back_everything(db) -> None:
    class Boom(Exception):
        pass

    try:
        with db.transaction():
            db.characters.save(Character(id="c4", name="Dave"))
            db.messages.append("c4", ChatMessage(id="", role="user", content="hi"))
            db.settings.set("temp", "value")
            raise Boom("业务中断")
    except Boom:
        pass
    assert db.characters.get("c4") is None
    assert db.messages.count("c4") == 0
    assert db.settings.get("temp") is None
