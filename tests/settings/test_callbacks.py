"""变更订阅测试：set 调用线程同步执行 + 单个回调异常不影响其他回调。"""
from __future__ import annotations

import threading

import pytest

from nexus_ai.services.settings import SettingsServiceImpl


class TestChangedCallbacks:
    def test_callback_runs_synchronously_in_caller_thread(self, service):
        seen: list[int] = []
        caller_thread = threading.get_ident()

        def cb(key, old, new):
            seen.append(threading.get_ident())

        service.add_changed_callback(cb)
        service.set("chat.temperature", 1.0)
        assert seen == [caller_thread], "回调必须在 set 调用线程同步执行"

    def test_middle_callback_failure_does_not_block_others(self, service):
        """注册 3 个回调，第 2 个抛异常，第 1、3 个仍被调用。"""
        calls: list[str] = []

        def first(key, old, new):
            calls.append("first")

        def boom(key, old, new):
            calls.append("boom")
            raise RuntimeError("回调内部错误")

        def third(key, old, new):
            calls.append("third")

        service.add_changed_callback(first)
        service.add_changed_callback(boom)
        service.add_changed_callback(third)

        service.set("memory.inject_max_items", 10)

        assert calls == ["first", "boom", "third"]
        assert service.get("memory.inject_max_items") == 10

    def test_callback_exception_does_not_break_set(self, service):
        service.add_changed_callback(lambda k, o, n: 1 / 0)
        service.set("ui.theme", "light")  # 不应抛 ZeroDivisionError
        assert service.get("ui.theme") == "light"

    def test_remove_callback(self, service):
        calls: list[str] = []

        def cb(key, old, new):
            calls.append(key)

        service.add_changed_callback(cb)
        assert service.changed_callbacks == (cb,)
        service.remove_changed_callback(cb)
        assert service.changed_callbacks == ()
        service.set("ui.theme", "light")
        assert calls == []

    def test_add_same_callback_twice_registers_once(self, service):
        calls: list[str] = []

        def cb(key, old, new):
            calls.append(key)

        service.add_changed_callback(cb)
        service.add_changed_callback(cb)
        service.set("ui.theme", "light")
        assert len(calls) == 1

    def test_callback_receives_old_and_new(self, service):
        events: list[tuple] = []
        service.add_changed_callback(lambda k, o, n: events.append((k, o, n)))
        service.set("chat.temperature", 1.5)
        assert events[0][0] == "chat.temperature"
        assert events[0][2] == pytest.approx(1.5)
