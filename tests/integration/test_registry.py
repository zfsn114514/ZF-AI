"""ServiceRegistry 探测与自动升级测试。

验收：服务全缺时全 Mock 也要绿；任一真实服务在位时自动升级。
真实服务通过向 ``sys.modules`` 注入约定工厂的假模块来模拟——
这正是各服务 Agent 交付 ``__init__.py`` 工厂后的实际形态。
"""
from __future__ import annotations

import sys
import types

import pytest

from nexus_ai.runtime.registry import ServiceRegistry
from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    CharacterService,
    ChatMessage,
    Services,
)
from nexus_ai.ui.viewmodels.mocks import MockCharacterService


# ---------------------------------------------------------------------------
# 工具：构造满足 CharacterService 协议的假真实服务模块
# ---------------------------------------------------------------------------

def _install_fake_characters_module(monkeypatch: pytest.MonkeyPatch) -> type:
    """注入 ``nexus_ai.services.characters`` 假模块，返回服务实现类。"""

    class RealCharacterService:
        def list_characters(self) -> list[Character]:
            return [Character(id="real-1", name="真实角色")]

        def get_character(self, character_id: str) -> Character | None:
            if character_id == "real-1":
                return Character(id="real-1", name="真实角色")
            return None

        def save_character(self, character: Character) -> Character:
            return character

        def delete_character(self, character_id: str) -> None:
            return None

    module = types.ModuleType("nexus_ai.services.characters")
    module.create_character_service = lambda repository=None: RealCharacterService()
    monkeypatch.setitem(sys.modules, "nexus_ai.services.characters", module)
    return RealCharacterService


@pytest.fixture
def isolated_real_modules(monkeypatch: pytest.MonkeyPatch):
    """屏蔽已交付的真实服务模块（sys.modules 置 None 使导入直接失败），
    隔离其他 Agent 的交付进度，保证本文件用例确定性。

    V0.2 新增槽位（memory / relationship / journal / simulation / persona /
    router）同样要屏蔽——否则「全部缺失」的用例会看到真实服务。
    """
    for name in (
        "nexus_ai.services.characters",
        "nexus_ai.services.chat",
        "nexus_ai.services.providers",
        "nexus_ai.services.settings",
        "nexus_ai.services.voice",
        "nexus_ai.services.memory",
        "nexus_ai.services.relationship",
        "nexus_ai.services.journal",
        "nexus_ai.services.simulation",
        "nexus_ai.services.characters.persona",
    ):
        monkeypatch.setitem(sys.modules, name, None)
    yield


# ---------------------------------------------------------------------------
# 探测 / 降级
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_all_missing_services_fall_back_to_mock(isolated_real_modules) -> None:
    """五个服务模块全部缺失：全 Mock 兜底，构建成功且来源如实记录。"""
    registry = ServiceRegistry()
    services = registry.build_services()

    assert isinstance(services, Services)
    for slot in ("characters", "chat", "providers", "settings", "voice"):
        assert getattr(services, slot) is not None
    assert registry.real_service_slots() == ()
    assert all(r.source == "mock" for r in registry.reports)
    assert all("未找到" in r.detail for r in registry.reports)


@pytest.mark.integration
def test_force_mock_skips_probing(monkeypatch: pytest.MonkeyPatch) -> None:
    """force_mock=True：即使真实模块在位也强制 Mock（UI 开发/冒烟模式）。"""
    _install_fake_characters_module(monkeypatch)
    registry = ServiceRegistry(force_mock=True)
    services = registry.build_services()

    assert isinstance(services.characters, MockCharacterService)
    assert registry.real_service_slots() == ()
    assert all(r.source == "mock" for r in registry.reports)


@pytest.mark.integration
def test_real_service_auto_upgrade(monkeypatch: pytest.MonkeyPatch, isolated_real_modules) -> None:
    """任一真实服务在位即自动升级：characters 真实，其余仍 Mock。"""
    impl_cls = _install_fake_characters_module(monkeypatch)
    registry = ServiceRegistry()
    services = registry.build_services()

    assert isinstance(services.characters, impl_cls)
    assert isinstance(services.chat, object)  # 其余槽位仍可用
    assert registry.real_service_slots() == ("characters",)

    report = registry.reports[0]
    assert report.slot == "characters"
    assert report.source == "real"
    assert "create_character_service" in report.detail


@pytest.mark.integration
def test_factory_exception_falls_back_to_mock(monkeypatch: pytest.MonkeyPatch, isolated_real_modules) -> None:
    """工厂函数抛异常：降级 Mock，异常信息记录在报告里。"""

    def _boom() -> None:
        raise RuntimeError("数据库被外星人偷走了")

    module = types.ModuleType("nexus_ai.services.characters")
    module.create_character_service = lambda repository=None: _boom()
    monkeypatch.setitem(sys.modules, "nexus_ai.services.characters", module)

    registry = ServiceRegistry()
    services = registry.build_services()
    assert isinstance(services.characters, MockCharacterService)
    report = registry.reports[0]
    assert report.source == "mock"
    assert "RuntimeError" in report.detail


@pytest.mark.integration
def test_protocol_violation_falls_back_to_mock(monkeypatch: pytest.MonkeyPatch, isolated_real_modules) -> None:
    """工厂返回不满足协议的对象（缺方法）：降级 Mock。"""

    class Broken:  # 缺 save_character / delete_character
        def list_characters(self):
            return []

        def get_character(self, character_id):
            return None

    module = types.ModuleType("nexus_ai.services.characters")
    module.create_character_service = lambda repository=None: Broken()
    monkeypatch.setitem(sys.modules, "nexus_ai.services.characters", module)

    registry = ServiceRegistry()
    services = registry.build_services()
    assert isinstance(services.characters, MockCharacterService)
    assert registry.reports[0].source == "mock"
    assert "协议" in registry.reports[0].detail


@pytest.mark.integration
def test_probe_override_used_directly(isolated_real_modules) -> None:
    """probe_overrides：不 import 任何模块即可注入测试替身。"""

    class StubSettings:
        def get(self, key, default=None):
            return "stub"

        def set(self, key, value):
            return None

    registry = ServiceRegistry(probe_overrides={"settings": StubSettings})
    services = registry.build_services()
    assert isinstance(services.settings, StubSettings)
    assert services.settings.get("x") == "stub"
    assert registry.real_service_slots() == ("settings",)


@pytest.mark.integration
def test_close_real_services_calls_service_close_method() -> None:
    """close_real_services：只调用服务自身的 close/shutdown，无方法则跳过。"""
    closed: list[str] = []

    class CloseableCharacterService:
        def list_characters(self):
            return []

        def get_character(self, character_id):
            return None

        def save_character(self, character):
            return character

        def delete_character(self, character_id):
            return None

        def close(self) -> None:
            closed.append("characters.close")

    class StubChat:  # 无任何关闭方法 → 跳过
        def get_history(self, character_id):
            return []

        def send_message(self, *a, **kw):
            return ""

        def cancel_generation(self, generation_id):
            return None

    registry = ServiceRegistry(
        probe_overrides={
            "characters": CloseableCharacterService,
            "chat": StubChat,
        }
    )
    registry.build_services()
    registry.close_real_services()
    assert closed == ["characters.close"]
    # 幂等：重复关闭不报错
    registry.close_real_services()


@pytest.mark.integration
def test_close_real_services_swallows_close_errors() -> None:
    """单个服务 close 抛异常：记录后继续关闭其余服务，不抛出。"""
    closed: list[str] = []

    class BadService:
        def list_characters(self):
            return []

        def get_character(self, character_id):
            return None

        def save_character(self, character):
            return character

        def delete_character(self, character_id):
            return None

        def close(self) -> None:
            raise RuntimeError("close 爆炸")

    class GoodService:
        def get(self, key, default=None):
            return None

        def set(self, key, value):
            return None

        def close(self) -> None:
            closed.append("settings.close")

    registry = ServiceRegistry(
        probe_overrides={"characters": BadService, "settings": GoodService}
    )
    registry.build_services()
    registry.close_real_services()  # 不应抛出
    assert closed == ["settings.close"]


@pytest.mark.integration
def test_chat_message_contract_via_real_upgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    """升级后的真实服务返回的数据必须满足 UI 数据类契约。"""
    impl_cls = _install_fake_characters_module(monkeypatch)
    registry = ServiceRegistry()
    services = registry.build_services()

    chars = services.characters.list_characters()
    assert len(chars) == 1
    assert isinstance(chars[0], Character)
    assert services.characters.get_character("real-1").name == "真实角色"
    assert services.characters.get_character("nope") is None
