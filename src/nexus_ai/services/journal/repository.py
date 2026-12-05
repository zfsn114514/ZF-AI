"""日记仓库协议 + 内存实现 + JSON 文件持久化实现。

表结构归 Agent 02（``journals``），本模块**不写 SQL、不 import nexus_ai.db**：
对外只暴露协议与可注入实现，Agent 08 / Agent 02 落地 SQLite 后由工厂切换。

持久化说明
----------
默认工厂 ``create_journal_service()`` 使用 JSON 文件后端（``JsonFileJournalRepository``），
保证「关掉软件再打开日记还在」；它不触碰 db/**，也不与 Agent 02 的表冲突。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Protocol, runtime_checkable

from .models import JournalEntry

__all__ = [
    "JournalRepository",
    "InMemoryJournalRepository",
    "JsonFileJournalRepository",
    "new_entry_id",
]


def new_entry_id() -> str:
    return uuid.uuid4().hex[:12]


@runtime_checkable
class JournalRepository(Protocol):
    """日记仓库协议。"""

    def list_entries(self, character_id: str, limit: int = 30) -> list[JournalEntry]: ...

    def get_by_date(self, character_id: str, date: str) -> JournalEntry | None: ...

    def get(self, entry_id: str) -> JournalEntry | None: ...

    def save(self, entry: JournalEntry) -> JournalEntry: ...

    def delete(self, entry_id: str) -> None: ...


class InMemoryJournalRepository:
    """内存实现：进程内保存，重启丢失（仅用于测试与兜底）。"""

    def __init__(self) -> None:
        self._rows: dict[str, JournalEntry] = {}
        self._lock = threading.RLock()

    def list_entries(self, character_id: str, limit: int = 30) -> list[JournalEntry]:
        with self._lock:
            rows = [e for e in self._rows.values() if e.character_id == character_id]
        rows.sort(key=lambda e: (e.entry_date, e.created_at), reverse=True)
        return rows[:limit] if limit and limit > 0 else rows

    def get_by_date(self, character_id: str, date: str) -> JournalEntry | None:
        with self._lock:
            fallback = None
            for entry in self._rows.values():
                if entry.character_id != character_id or entry.entry_date != date:
                    continue
                if entry.source != "manual":
                    return entry
                fallback = fallback or entry
            return fallback

    def get(self, entry_id: str) -> JournalEntry | None:
        with self._lock:
            return self._rows.get(entry_id)

    def save(self, entry: JournalEntry) -> JournalEntry:
        with self._lock:
            self._rows[entry.id] = entry
        return entry

    def delete(self, entry_id: str) -> None:
        with self._lock:
            self._rows.pop(entry_id, None)


class JsonFileJournalRepository:
    """JSON 文件后端：跨进程持久化，不依赖 db/**。

    文件结构::

        {"entries": [ {..JournalEntry as dict..}, ... ]}
    """

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()
        self._rows: dict[str, JournalEntry] = {}
        self._loaded = False

    # -- 内部 ----------------------------------------------------------
    def _load(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._rows = {}
            if self._path.exists():
                try:
                    payload = json.loads(self._path.read_text(encoding="utf-8"))
                    for raw in payload.get("entries", []):
                        entry = JournalEntry(
                            id=str(raw.get("id", "")),
                            character_id=str(raw.get("character_id", "")),
                            entry_date=str(raw.get("entry_date") or raw.get("date", "")),
                            content=str(raw.get("content", "")),
                            mood=str(raw.get("mood", "平静")),
                            created_at=str(raw.get("created_at", "")),
                            updated_at=str(raw.get("updated_at", "")),
                            source=str(raw.get("source") or ("manual" if raw.get("manual") else "auto")),
                        )
                        if entry.id:
                            self._rows[entry.id] = entry
                except Exception:  # noqa: BLE001 - 文件损坏不应阻断使用
                    self._rows = {}
            self._loaded = True

    def _flush(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "entries": [
                {
                    "id": e.id,
                    "character_id": e.character_id,
                    "entry_date": e.entry_date,
                    "content": e.content,
                    "mood": e.mood,
                    "created_at": e.created_at,
                    "updated_at": e.updated_at,
                    "source": e.source,
                }
                for e in self._rows.values()
            ]
        }
        # 原子写：先写临时文件再替换，避免半截文件
        fd, tmp = tempfile.mkstemp(
            dir=str(self._path.parent), prefix=".journal-", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # -- 协议方法 ------------------------------------------------------
    def list_entries(self, character_id: str, limit: int = 30) -> list[JournalEntry]:
        self._load()
        with self._lock:
            rows = [e for e in self._rows.values() if e.character_id == character_id]
        rows.sort(key=lambda e: (e.entry_date, e.created_at), reverse=True)
        return rows[:limit] if limit and limit > 0 else rows

    def get_by_date(self, character_id: str, date: str) -> JournalEntry | None:
        self._load()
        with self._lock:
            fallback = None
            for entry in self._rows.values():
                if entry.character_id != character_id or entry.entry_date != date:
                    continue
                if entry.source != "manual":
                    return entry
                fallback = fallback or entry
            return fallback

    def get(self, entry_id: str) -> JournalEntry | None:
        self._load()
        with self._lock:
            return self._rows.get(entry_id)

    def save(self, entry: JournalEntry) -> JournalEntry:
        self._load()
        with self._lock:
            self._rows[entry.id] = entry
            self._flush()
        return entry

    def delete(self, entry_id: str) -> None:
        self._load()
        with self._lock:
            if self._rows.pop(entry_id, None) is not None:
                self._flush()
