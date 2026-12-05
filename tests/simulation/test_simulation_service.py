"""SimulationService 测试（ADR-05 离线推进）。"""
from datetime import datetime, timedelta, timezone

import pytest

from nexus_ai.services.simulation import (
    InMemorySimClockRepository,
    InMemorySimEventRepository,
    JsonFileSimulationRepository,
    SimulationService,
    create_simulation_service,
)


class _FakeClock:
    """可推进的真实时间源。"""

    def __init__(self, start: datetime):
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current = self.current + timedelta(seconds=seconds)


@pytest.fixture()
def fake_clock():
    return _FakeClock(datetime(2026, 11, 21, 8, 0, 0, tzinfo=timezone.utc))


def _service(fake_clock, **kwargs):
    return SimulationService(
        InMemorySimClockRepository(),
        InMemorySimEventRepository(),
        real_time_provider=fake_clock,
        **kwargs,
    )


def test_now_initialises_with_real_time(fake_clock):
    svc = _service(fake_clock)
    now = svc.now("char-lin")
    assert now.startswith("2026-11-21T08:00:00")


def test_now_advances_with_real_time(fake_clock):
    svc = _service(fake_clock)
    first = svc.now("char-lin")
    fake_clock.advance(60)
    second = svc.now("char-lin")
    assert second > first


def test_offline_three_hours_advance(fake_clock):
    """关掉软件 3 小时再打开：虚拟时间前进 3 小时。"""
    svc = _service(fake_clock)
    before = svc.now("char-lin")

    fake_clock.advance(3 * 3600)  # 软件"关闭"期间真实时间流逝
    after = svc.now("char-lin")

    before_dt = datetime.fromisoformat(before)
    after_dt = datetime.fromisoformat(after)
    assert (after_dt - before_dt) == timedelta(hours=3)


def test_events_generated_for_elapsed_hours(fake_clock):
    svc = _service(fake_clock)
    svc.now("char-lin")
    fake_clock.advance(3 * 3600)
    svc.now("char-lin")

    events = svc.list_events("char-lin")
    assert len(events) >= 3
    assert all(e.summary for e in events)


def test_at_most_one_event_per_hour(fake_clock):
    svc = _service(fake_clock)
    svc.now("char-lin")
    fake_clock.advance(5 * 3600)
    svc.now("char-lin")

    hours = [e.event_at[:13] for e in svc.list_events("char-lin")]
    assert len(hours) == len(set(hours))


def test_event_is_deterministic_for_same_character_and_hour(fake_clock):
    svc_a = _service(fake_clock)
    svc_b = _service(fake_clock)
    svc_a.now("char-lin")
    svc_b.now("char-lin")
    fake_clock.advance(3600)
    svc_a.now("char-lin")
    svc_b.now("char-lin")

    a = svc_a.list_events("char-lin")
    b = svc_b.list_events("char-lin")
    assert [e.summary for e in a] == [e.summary for e in b]


def test_different_characters_get_different_activities(fake_clock):
    svc = _service(fake_clock)
    svc.now("char-lin")
    svc.now("char-alpha")
    fake_clock.advance(4 * 3600)
    svc.now("char-lin")
    svc.now("char-alpha")

    lin = [e.summary for e in svc.list_events("char-lin")]
    alpha = [e.summary for e in svc.list_events("char-alpha")]
    assert lin != alpha


def test_advance_manual(fake_clock):
    svc = _service(fake_clock)
    first = svc.now("char-lin")
    second = svc.advance("char-lin", 3600)
    assert datetime.fromisoformat(second) - datetime.fromisoformat(first) == timedelta(hours=1)


def test_advance_generates_events(fake_clock):
    svc = _service(fake_clock)
    svc.now("char-lin")
    svc.advance("char-lin", 2 * 3600)
    assert len(svc.list_events("char-lin")) >= 2


def test_tick_returns_new_events_only(fake_clock):
    svc = _service(fake_clock)
    svc.now("char-lin")
    fake_clock.advance(3600)
    first = svc.tick("char-lin")
    second = svc.tick("char-lin")
    assert len(first) >= 1
    assert second == []


def test_list_events_limit(fake_clock):
    svc = _service(fake_clock)
    svc.now("char-lin")
    fake_clock.advance(10 * 3600)
    svc.now("char-lin")
    assert len(svc.list_events("char-lin", limit=3)) == 3


def test_speed_multiplier(fake_clock):
    svc = _service(fake_clock, speed=60.0)
    before = svc.now("char-lin")
    fake_clock.advance(60)
    after = svc.now("char-lin")
    delta = datetime.fromisoformat(after) - datetime.fromisoformat(before)
    assert delta == timedelta(hours=1)


def test_json_backend_persists_clock(tmp_path):
    path = tmp_path / "simulation.json"
    repo = JsonFileSimulationRepository(path)
    clock = _FakeClock(datetime(2026, 11, 21, 8, 0, 0, tzinfo=timezone.utc))
    svc = SimulationService(repo, repo, real_time_provider=clock)
    svc.now("char-lin")
    clock.advance(7200)
    svc.now("char-lin")

    reopened = SimulationService(
        JsonFileSimulationRepository(path),
        JsonFileSimulationRepository(path),
        real_time_provider=clock,
    )
    events = reopened.list_events("char-lin")
    assert len(events) >= 2


def test_factory_uses_json_backend(tmp_path):
    svc = create_simulation_service(data_dir=tmp_path)
    svc.now("char-lin")
    assert (tmp_path / "simulation.json").exists()
