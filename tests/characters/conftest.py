"""角色服务测试夹具：内存仓库与 SQLite 仓库两套实现的参数化测试。

``SqliteCharacterRepository`` 是**测试专用替身**：验证服务能与任意满足
``CharacterRepository`` 协议的真实存储协作（含多进程重启式持久化语义）。
Agent 02 的正式 SQLite 仓库就绪后，在参数表中追加即可，测试逻辑不变。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest

from nexus_ai.core.models import Character
from nexus_ai.services.characters import (
    CharacterServiceImpl,
    InMemoryCharacterRepository,
)


class SqliteCharacterRepository:
    """最小 SQLite 仓库替身（协议符合性验证用）。

    数据落盘到临时文件，支持「关闭服务 → 重新打开 → 数据仍在」的持久化断言。
    """

    def __init__(self, db_path: Path) -> None:
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS characters (
                id TEXT PRIMARY KEY, name TEXT, persona TEXT, greeting TEXT,
                tags TEXT, avatar_color TEXT, model_id TEXT,
                created_at TEXT, updated_at TEXT
            )
            """
        )
        self._conn.commit()
        self._lock = threading.RLock()

    def _row_to_character(self, row) -> Character:
        return Character(
            id=row[0],
            name=row[1],
            persona=row[2],
            greeting=row[3],
            tags=json.loads(row[4]),
            avatar_color=row[5],
            model_id=row[6],
            created_at=row[7],
            updated_at=row[8],
        )

    def list_all(self) -> list[Character]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id,name,persona,greeting,tags,avatar_color,model_id,"
                "created_at,updated_at FROM characters"
            ).fetchall()
            return [self._row_to_character(r) for r in rows]

    def get(self, character_id: str) -> Character | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id,name,persona,greeting,tags,avatar_color,model_id,"
                "created_at,updated_at FROM characters WHERE id=?",
                (character_id,),
            ).fetchone()
            return self._row_to_character(row) if row else None

    def put(self, character: Character) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO characters VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    character.id,
                    character.name,
                    character.persona,
                    character.greeting,
                    json.dumps(character.tags, ensure_ascii=False),
                    character.avatar_color,
                    character.model_id,
                    character.created_at,
                    character.updated_at,
                ),
            )
            self._conn.commit()

    def delete(self, character_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM characters WHERE id=?", (character_id,))
            self._conn.commit()

    def is_empty(self) -> bool:
        with self._lock:
            (count,) = self._conn.execute(
                "SELECT COUNT(*) FROM characters"
            ).fetchone()
            return count == 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()


@pytest.fixture(params=["memory", "sqlite"], ids=["memory-repo", "sqlite-repo"])
def repo(request, tmp_path: Path):
    """两套仓库实现：内存 dict 与 SQLite 落盘替身。"""
    if request.param == "memory":
        yield InMemoryCharacterRepository()
    else:
        r = SqliteCharacterRepository(tmp_path / "characters.db")
        yield r
        r.close()


@pytest.fixture
def service(repo) -> CharacterServiceImpl:
    """基于参数化仓库构建、结束时等待落盘并关闭的服务。"""
    svc = CharacterServiceImpl(repo)
    yield svc
    svc.close()
