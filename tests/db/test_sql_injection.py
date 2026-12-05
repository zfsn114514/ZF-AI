"""SQL 注入防护：全部 SQL 参数化，恶意输入按字面量存储。"""
from __future__ import annotations

import sqlite3

from nexus_ai.db import Database
from nexus_ai.db.types import Character, ChatMessage, ProviderConfig

PAYLOADS = [
    "x'; DROP TABLE characters; --",
    "x' OR '1'='1",
    '"); DELETE FROM chat_messages; --',
    "中文'单引号\"双引号混合",
    "𝄞 emoji 'quoted'",
]


def test_malicious_character_name_stored_literally(db) -> None:
    for i, payload in enumerate(PAYLOADS):
        saved = db.characters.save(Character(id=f"inj-{i}", name=payload))
        fetched = db.characters.get(f"inj-{i}")
        assert fetched is not None and fetched.name == payload


def test_injection_does_not_drop_tables(db) -> None:
    db.characters.save(Character(id="v", name=PAYLOADS[0]))
    # 表仍然存在且数据完整
    assert db.characters.get("v") is not None
    db.characters.save(Character(id="v2", name="正常"))
    assert len(db.characters.list()) == 2


def test_injection_in_message_content(db, character) -> None:
    payload = "'); UPDATE characters SET name='hacked'; --"
    db.messages.append("char-1", ChatMessage(id="", role="user", content=payload))
    fetched = db.messages.list_by_character("char-1")[0]
    assert fetched.content == payload
    # characters 表未被篡改
    assert db.characters.get("char-1").name == "Alice"


def test_injection_in_settings_key_and_value(db) -> None:
    db.settings.set("k'; DROP TABLE settings_kv; --", {"v": "1' OR '1'='1"})
    assert db.settings.get("k'; DROP TABLE settings_kv; --") == {"v": "1' OR '1'='1"}
    # settings_kv 仍可用
    db.settings.set("still-alive", True)
    assert db.settings.get("still-alive") is True


def test_injection_in_provider_fields(db) -> None:
    config = ProviderConfig(
        id="p'; DROP TABLE providers; --",
        name="' OR '1'='1",
        api_key="sk-' OR 1=1 --",
    )
    db.providers.save(config)
    fetched = db.providers.get("p'; DROP TABLE providers; --")
    assert fetched is not None
    assert fetched.api_key == "sk-' OR 1=1 --"
    assert db.providers.list()


def test_no_fstring_sql_in_source() -> None:
    """静态检查（AST）：不存在把用户输入拼进 SQL 的 f-string。

    允许的两类例外（均不引入注入面）：

    1. 插值表达式是 ``int(...)`` 强转——如 ``PRAGMA busy_timeout``，
       该语句不支持绑定参数，且输入已被收敛为整数。
    2. 插值是本地变量 ``assignments``——它由**固定列白名单**
       （``_UPDATABLE``）拼出的 ``"col = ?, col = ?"`` 片段，
       列名不来自请求，值仍以绑定参数传入。
    """
    import ast
    from pathlib import Path

    source_dir = Path(__file__).resolve().parents[2] / "src" / "nexus_ai" / "db"
    sql_keywords = ("SELECT", "INSERT", "UPDATE", "DELETE", "PRAGMA", "CREATE", "DROP")
    safe_dynamic_names = {"assignments"}

    for py_file in sorted(source_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.JoinedStr):
                continue
            first_const = next(
                (
                    v.value
                    for v in node.values
                    if isinstance(v, ast.Constant) and isinstance(v.value, str)
                ),
                "",
            )
            if not first_const.lstrip().upper().startswith(sql_keywords):
                continue
            for part in node.values:
                if not isinstance(part, ast.FormattedValue):
                    continue
                is_int_cast = (
                    isinstance(part.value, ast.Call)
                    and isinstance(part.value.func, ast.Name)
                    and part.value.func.id == "int"
                )
                is_whitelisted_clause = (
                    isinstance(part.value, ast.Name)
                    and part.value.id in safe_dynamic_names
                )
                assert is_int_cast or is_whitelisted_clause, (
                    f"{py_file.name}: SQL f-string 存在不安全插值，请改为绑定参数"
                )


def test_database_facade_transaction_alias(tmp_path) -> None:
    db = Database(tmp_path / "nexus.db")
    try:
        with db.transaction():
            db.settings.set("in-txn", 1)
        assert db.settings.get("in-txn") == 1
        assert not db.connections.in_transaction()
    finally:
        db.close()
        db.close()  # 幂等
