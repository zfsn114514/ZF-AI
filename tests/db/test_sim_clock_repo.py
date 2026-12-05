"""虚拟时钟与生活事件流仓储：CRUD、排序、约束、级联。

字段命名说明：core.models.SimEvent 用 ``event_at``，数据库列名为
``at``，差异由 db 层别名映射收敛。
"""
from __future__ import annotations

import sqlite3

import pytest

from nexus_ai.db.repositories import SimClockRepository
from nexus_ai.db.types import Character, SimClock, SimEvent

from .conftest import field


def make_clock(character_id: str = "char-1", **kwargs) -> SimClock:
    payload = {
        "character_id": character_id,
        "virtual_now": "2026-11-21T09:00:00+00:00",
        "last_real_time": "2026-11-21T08:00:00+00:00",
    }
    payload.update(kwargs)
    return SimClock(**payload)


def make_event(character_id: str = "char-1", at: str = "", **kwargs) -> SimEvent:
    payload = {
        "id": "",
        "character_id": character_id,
        "event_at": at,
        "kind": "activity",
        "summary": "在花园里散步",
    }
    payload.update(kwargs)
    return SimEvent(**payload)


def event_at(event) -> str:
    return field(event, "event_at", "at", default="")


def test_upsert_then_get(db, character) -> None:
    saved = db.sim_clock.upsert(make_clock())
    assert saved.character_id == "char-1"
    assert saved.speed == pytest.approx(1.0)
    assert saved.updated_at
    fetched = db.sim_clock.get("char-1")
    assert fetched is not None
    assert fetched.virtual_now == "2026-11-21T09:00:00+00:00"
    assert fetched.last_real_time == "2026-11-21T08:00:00+00:00"


def test_upsert_overwrites_same_character(db, character) -> None:
    db.sim_clock.upsert(make_clock(virtual_now="2026-11-21T09:00:00+00:00", speed=1.0))
    updated = db.sim_clock.upsert(
        make_clock(virtual_now="2026-11-22T09:00:00+00:00", speed=2.5)
    )
    assert updated.virtual_now == "2026-11-22T09:00:00+00:00"
    assert updated.speed == pytest.approx(2.5)
    rows = db.connections.connection.execute(
        "SELECT COUNT(*) FROM sim_clock WHERE character_id = 'char-1'"
    ).fetchone()[0]
    assert rows == 1


def test_get_missing_returns_none(db) -> None:
    assert db.sim_clock.get("ghost") is None


def test_speed_must_be_positive(db, character) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.sim_clock.upsert(make_clock(speed=0.0))
    with pytest.raises(sqlite3.IntegrityError):
        db.sim_clock.upsert(make_clock(speed=-1.0))


def test_foreign_key_rejects_unknown_character(db) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.sim_clock.upsert(make_clock("ghost"))


def test_append_event_and_list(db, character) -> None:
    stored = db.sim_clock.append_event(
        make_event(at="2026-11-21T10:00:00+00:00")
    )
    assert stored.id
    assert event_at(stored) == "2026-11-21T10:00:00+00:00"
    events = db.sim_clock.list_events("char-1")
    assert len(events) == 1
    assert events[0].summary == "在花园里散步"
    assert event_at(events[0]) == "2026-11-21T10:00:00+00:00"


def test_events_sorted_by_virtual_time_desc(db, character) -> None:
    db.sim_clock.append_event(make_event(at="2026-11-21T09:00:00+00:00", summary="早"))
    db.sim_clock.append_event(make_event(at="2026-11-21T12:00:00+00:00", summary="午"))
    db.sim_clock.append_event(make_event(at="2026-11-21T10:00:00+00:00", summary="中"))
    events = db.sim_clock.list_events("char-1")
    assert [e.summary for e in events] == ["午", "中", "早"]


def test_events_respect_limit(db, character) -> None:
    for hour in range(5):
        db.sim_clock.append_event(
            make_event(at=f"2026-11-21T{hour:02d}:00:00+00:00", summary=f"e{hour}")
        )
    limited = db.sim_clock.list_events("char-1", limit=2)
    assert [e.summary for e in limited] == ["e4", "e3"]


def test_event_defaults_at_to_now_when_missing(db, character) -> None:
    stored = db.sim_clock.append_event(make_event(at=""))
    assert event_at(stored)
    assert event_at(stored).endswith("+00:00")


def test_events_scoped_to_character(db, character) -> None:
    db.characters.save(Character(id="char-2", name="乙"))
    db.sim_clock.append_event(make_event("char-1", summary="甲的事件"))
    db.sim_clock.append_event(make_event("char-2", summary="乙的事件"))
    assert [e.summary for e in db.sim_clock.list_events("char-1")] == ["甲的事件"]


def test_foreign_key_cascade_on_character_delete(db, character) -> None:
    db.sim_clock.upsert(make_clock())
    db.sim_clock.append_event(make_event())
    db.connections.connection.execute("DELETE FROM characters WHERE id = 'char-1'")
    assert db.sim_clock.get("char-1") is None
    assert db.sim_clock.list_events("char-1") == []


def test_protocol_conformance(db) -> None:
    assert isinstance(db.sim_clock, SimClockRepository)
