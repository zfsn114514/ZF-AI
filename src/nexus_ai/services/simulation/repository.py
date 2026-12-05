"""虚拟时钟 / 事件仓库协议 + 内存实现 + JSON 文件持久化实现。

表结构归 Agent 02（``sim_clock`` / ``sim_events``），本模块**不写 SQL、
不 import nexus_ai.db**。默认工厂使用 JSON 文件后端，保证「关掉软件 3 小时
再打开，时间继续往前走」。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Protocol, runtime_checkable

from .models import SimClock, SimEvent

__all__ = [
    "SimClockRepository",
    "SimEventRepository",
    "InMemorySimClockRepository",
    "InMemorySimEventRepository",
    "JsonFileSimulationRepository",
    "new_event_id",
]


def new_event_id() -> str:
    return uuid.uuid4().hex[:12]


@runtime_checkable
class SimClockRepository(Protocol):
    """虚拟时钟仓库协议。"""

    def get_clock(self, character_id: str) -> SimClock | None: ...

    def save_clock(self, clock: SimClock) -> SimClock: ...


@runtime_checkable
class SimEventRepository(Protocol):
    """虚拟事件仓库协议。"""

    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]: ...

    def add_event(self, event: SimEvent) -> SimEvent: ...

    def count_events(self, character_id: str) -> int: ...


class InMemorySimClockRepository:
    """内存时钟仓库（测试与兜底）。"""

    def __init__(self) -> None:
        self._rows: dict[str, SimClock] = {}
        self._lock = threading.RLock()

    def get_clock(self, character_id: str) -> SimClock | None:
        with self._lock:
            return self._rows.get(character_id)

    def save_clock(self, clock: SimClock) -> SimClock:
        with self._lock:
            self._rows[clock.character_id] = clock
        return clock


class InMemorySimEventRepository:
    """内存事件仓库（测试与兜底）。"""

    def __init__(self) -> None:
        self._rows: list[SimEvent] = []
        self._lock = threading.RLock()

    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]:
        with self._lock:
            rows = [e for e in self._rows if e.character_id == character_id]
        rows.sort(key=lambda e: e.event_at, reverse=True)
        return rows[:limit] if limit and limit > 0 else rows

    def add_event(self, event: SimEvent) -> SimEvent:
        with self._lock:
            self._rows.append(event)
        return event

    def count_events(self, character_id: str) -> int:
        with self._lock:
            return sum(1 for e in self._rows if e.character_id == character_id)


class JsonFileSimulationRepository:
    """JSON 文件后端：同时实现时钟与事件两个协议，跨进程持久化。"""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.RLock()
        self._clocks: dict[str, SimClock] = {}
        self._events: list[SimEvent] = []
        self._loaded = False

    # -- 内部 ----------------------------------------------------------
    def _load(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._clocks = {}
            self._events = []
            if self._path.exists():
                try:
                    payload = json.loads(self._path.read_text(encoding="utf-8"))
                    for raw in payload.get("clocks", []):
                        clock = SimClock(
                            character_id=str(raw.get("character_id", "")),
                            virtual_now=str(raw.get("virtual_now", "")),
                            last_real_time=str(raw.get("last_real_time", "")),
                            speed=float(raw.get("speed", 1.0) or 1.0),
                            last_event_hour=int(raw.get("last_event_hour", -1)),
                        )
                        if clock.character_id:
                            self._clocks[clock.character_id] = clock
                    for raw in payload.get("events", []):
                        self._events.append(
                            SimEvent(
                                id=str(raw.get("id", "")),
                                character_id=str(raw.get("character_id", "")),
                                event_at=str(raw.get("event_at") or raw.get("occurred_at", "")),
                                summary=str(raw.get("summary") or raw.get("text", "")),
                                kind=str(raw.get("kind", "activity")),
                            )
                        )
                except Exception:  # noqa: BLE001 - 文件损坏不应阻断使用
                    self._clocks = {}
                    self._events = []
            self._loaded = True

    def _flush(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "clocks": [
                {
                    "character_id": c.character_id,
                    "virtual_now": c.virtual_now,
                    "last_real_time": c.last_real_time,
                    "speed": c.speed,
                    "last_event_hour": c.last_event_hour,
                }
                for c in self._clocks.values()
            ],
            "events": [
                {
                    "id": e.id,
                    "character_id": e.character_id,
                    "event_at": e.event_at,
                    "summary": e.summary,
                    "kind": e.kind,
                }
                for e in self._events
            ],
        }
        fd, tmp = tempfile.mkstemp(
            dir=str(self._path.parent), prefix=".sim-", suffix=".tmp"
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

    # -- 时钟协议 ------------------------------------------------------
    def get_clock(self, character_id: str) -> SimClock | None:
        self._load()
        with self._lock:
            return self._clocks.get(character_id)

    def save_clock(self, clock: SimClock) -> SimClock:
        self._load()
        with self._lock:
            self._clocks[clock.character_id] = clock
            self._flush()
        return clock

    # -- 事件协议 ------------------------------------------------------
    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]:
        self._load()
        with self._lock:
            rows = [e for e in self._events if e.character_id == character_id]
        rows.sort(key=lambda e: e.event_at, reverse=True)
        return rows[:limit] if limit and limit > 0 else rows

    def add_event(self, event: SimEvent) -> SimEvent:
        self._load()
        with self._lock:
            self._events.append(event)
            self._flush()
        return event

    def count_events(self, character_id: str) -> int:
        self._load()
        with self._lock:
            return sum(1 for e in self._events if e.character_id == character_id)
