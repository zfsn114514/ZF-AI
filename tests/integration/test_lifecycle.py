"""AppLifecycle 启动顺序、cleanup 钩子与幂等 shutdown 测试。"""
from __future__ import annotations

import sys
import types

import pytest

from nexus_ai.runtime.lifecycle import AppLifecycle
from nexus_ai.runtime.registry import ServiceRegistry


class RecordingCharacterService:
    """带事件记录的最小 CharacterService 替身。"""

    def __init__(self, events: list[str]) -> None:
        self._events = events

    def list_characters(self):
        return []

    def get_character(self, character_id):
        return None

    def save_character(self, character):
        return character

    def delete_character(self, character_id):
        return None

    def close(self) -> None:
        self._events.append("characters.close")


class RecordingSettingsService:
    def __init__(self, events: list[str]) -> None:
        self._events = events

    def get(self, key, default=None):
        return None

    def set(self, key, value):
        return None

    def shutdown(self) -> None:
        self._events.append("settings.shutdown")


@pytest.fixture
def events() -> list[str]:
    return []


@pytest.fixture
def registry(events: list[str]) -> ServiceRegistry:
    return ServiceRegistry(
        probe_overrides={
            "characters": lambda: RecordingCharacterService(events),
            "settings": lambda: RecordingSettingsService(events),
        }
    )


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_startup_is_idempotent(registry: ServiceRegistry) -> None:
    lc = AppLifecycle(registry)
    s1 = lc.startup()
    s2 = lc.startup()
    assert s1 is s2
    assert lc.state == "started"


@pytest.mark.integration
def test_startup_after_shutdown_raises(registry: ServiceRegistry) -> None:
    lc = AppLifecycle(registry)
    lc.startup()
    lc.shutdown()
    with pytest.raises(RuntimeError):
        lc.startup()


@pytest.mark.integration
def test_startup_with_real_db_module(events: list[str]) -> None:
    """注入假 db 模块（约定工厂 create_database）：组件就绪并注册关闭钩子。"""

    class FakeDatabase:
        def __init__(self) -> None:
            self.closed = False

        def close(self) -> None:
            self.closed = True
            events.append("db.close")

    module = types.ModuleType("nexus_ai.db")
    module.create_database = lambda: FakeDatabase()
    saved = sys.modules.get("nexus_ai.db")
    sys.modules["nexus_ai.db"] = module
    try:
        lc = AppLifecycle(ServiceRegistry(probe_overrides={}))
        lc.startup()
        assert isinstance(lc.components["db"], FakeDatabase)
        lc.shutdown()
        assert lc.state == "shut_down"
    finally:
        if saved is None:
            sys.modules.pop("nexus_ai.db", None)
        else:
            sys.modules["nexus_ai.db"] = saved


@pytest.mark.integration
def test_db_without_factory_is_skipped() -> None:
    """db 模块只有 Database 门面、无工厂且未传 db_path：跳过，不猜路径。"""
    module = types.ModuleType("nexus_ai.db")

    class Database:
        def __init__(self, db_path) -> None:
            self.db_path = db_path

    module.Database = Database
    saved = sys.modules.get("nexus_ai.db")
    sys.modules["nexus_ai.db"] = module
    try:
        lc = AppLifecycle(ServiceRegistry(probe_overrides={}))
        lc.startup()
        assert "db" not in lc.components
        lc.shutdown()
    finally:
        if saved is None:
            sys.modules.pop("nexus_ai.db", None)
        else:
            sys.modules["nexus_ai.db"] = saved


@pytest.mark.integration
def test_db_facade_with_explicit_db_path(tmp_path) -> None:
    """主控显式传 db_path：探测到公共门面类 Database 即按路径实例化。"""
    module = types.ModuleType("nexus_ai.db")

    created: list[str] = []

    class Database:
        def __init__(self, db_path) -> None:
            self.db_path = db_path
            created.append(str(db_path))

        def close(self) -> None:
            created.append("closed")

    module.Database = Database
    saved = sys.modules.get("nexus_ai.db")
    sys.modules["nexus_ai.db"] = module
    try:
        db_file = tmp_path / "nexus.db"
        lc = AppLifecycle(ServiceRegistry(probe_overrides={}), db_path=str(db_file))
        lc.startup()
        # 显式路径必须被真正使用（门面类按该路径实例化）。
        # 其余 Database 实例来自各服务自身的兜底探测——本替身没有暴露任何
        # 仓库属性，服务拿不到仓储时只能自己开一份，这里不约束其数量。
        assert str(db_file) in created
        assert lc.components["db"].db_path == str(db_file)
        lc.shutdown()
        assert created[-1] == "closed"
    finally:
        if saved is None:
            sys.modules.pop("nexus_ai.db", None)
        else:
            sys.modules["nexus_ai.db"] = saved


# ---------------------------------------------------------------------------
# shutdown
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_shutdown_order_services_before_db(events: list[str]) -> None:
    """db 在服务仍打开时由服务先关闭，最后才轮到 db 的关闭钩子。"""

    class FakeDatabase:
        def close(self) -> None:
            events.append("db.close")

    db_module = types.ModuleType("nexus_ai.db")
    db_module.create_database = lambda: FakeDatabase()
    saved = sys.modules.get("nexus_ai.db")
    sys.modules["nexus_ai.db"] = db_module
    try:
        lc = AppLifecycle(
            ServiceRegistry(
                probe_overrides={"characters": lambda: RecordingCharacterService(events)}
            )
        )
        lc.startup()
        lc.shutdown()
        # 真实服务先关（registry.close_real_services），db 钩子最后执行
        assert events.index("characters.close") < events.index("db.close")
        assert events[-1] == "db.close"
    finally:
        if saved is None:
            sys.modules.pop("nexus_ai.db", None)
        else:
            sys.modules["nexus_ai.db"] = saved


@pytest.mark.integration
def test_shutdown_runs_user_hooks_lifo(registry: ServiceRegistry, events: list[str]) -> None:
    lc = AppLifecycle(registry)
    lc.startup()
    lc.register_cleanup("hook-A", lambda: events.append("hook-A"))
    lc.register_cleanup("hook-B", lambda: events.append("hook-B"))
    lc.shutdown()

    # 用户钩子 LIFO：B 先于 A；服务关闭先于用户钩子之后注册的部分
    assert events.index("hook-B") < events.index("hook-A")
    assert lc.state == "shut_down"


@pytest.mark.integration
def test_shutdown_is_idempotent(registry: ServiceRegistry, events: list[str]) -> None:
    lc = AppLifecycle(registry)
    lc.startup()
    lc.register_cleanup("once", lambda: events.append("once"))
    lc.shutdown()
    lc.shutdown()
    lc.shutdown()
    assert events.count("once") == 1


@pytest.mark.integration
def test_shutdown_before_startup_is_safe(registry: ServiceRegistry) -> None:
    lc = AppLifecycle(registry)
    lc.shutdown()  # 未启动即关闭：直接收敛为 shut_down
    assert lc.state == "shut_down"


@pytest.mark.integration
def test_hook_exception_does_not_block_other_hooks(
    registry: ServiceRegistry, events: list[str]
) -> None:
    def _bad() -> None:
        events.append("bad-ran")
        raise RuntimeError("钩子爆炸")

    lc = AppLifecycle(registry)
    lc.startup()
    lc.register_cleanup("bad", _bad)
    lc.register_cleanup("good", lambda: events.append("good-ran"))
    lc.shutdown()  # 不应抛出
    assert "bad-ran" in events and "good-ran" in events


@pytest.mark.integration
def test_voice_stop_listening_called_on_shutdown(events: list[str]) -> None:
    """shutdown 必须先停录音（voice.stop_listening）。"""
    from nexus_ai.ui.viewmodels.mocks import MockVoiceService

    class TrackingVoice(MockVoiceService):
        def stop_listening(self) -> None:
            events.append("voice.stop")
            super().stop_listening()

    lc = AppLifecycle(
        ServiceRegistry(probe_overrides={"voice": lambda: TrackingVoice()})
    )
    lc.startup()
    lc.shutdown()
    assert events == ["voice.stop"]
