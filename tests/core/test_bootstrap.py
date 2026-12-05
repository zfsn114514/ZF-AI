"""``bootstrap`` 装配层测试。

验收要点（对应 Agent 01 验收标准 4）：
* ``build_services()`` 永远返回五个槽位齐全的 ``Services``；
* 真实实现优先，缺失/失败/不合协议一律 Mock 兜底；
* 装配过程**永不抛异常**（双击启动不能崩）。
"""
from __future__ import annotations

import sys
import types

import pytest

import bootstrap
from bootstrap import SlotSpec, build_services, describe_services, shutdown_services
from nexus_ai.ui.viewmodels.interfaces import (
    CharacterService,
    ChatService,
    Services,
    SettingsService,
)

MOCK_CLASS_NAMES = {
    "characters": "MockCharacterService",
    "chat": "MockChatService",
    "providers": "MockProviderService",
    "settings": "MockSettingsService",
    "voice": "MockVoiceService",
    "memory": "MockMemoryService",
    "relationship": "MockRelationshipService",
    "journal": "MockJournalService",
    "simulation": "MockSimulationService",
    "persona": "MockPersonaService",
    "router": "MockModelRouter",
}


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

def install_fake_module(monkeypatch, name: str, **attrs) -> types.ModuleType:
    """把 ``name`` 伪造成一个已导入的模块（不落盘）。"""
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    return module


class GoodCharacterService:
    """满足 CharacterService 协议的最小实现。"""

    def list_characters(self):
        return []

    def get_character(self, character_id: str):
        return None

    def save_character(self, character):
        return character

    def delete_character(self, character_id: str) -> None:
        return None


# ---------------------------------------------------------------------------
# 基本装配
# ---------------------------------------------------------------------------

def test_all_slots_filled_in_default_environment():
    """真实环境（可能一半真实一半 Mock）也必须五槽齐全。"""
    services = build_services(use_registry=False)
    assert isinstance(services, Services)
    for slot in MOCK_CLASS_NAMES:
        assert getattr(services, slot) is not None, f"槽位 {slot} 为空"


def test_force_mock_uses_mocks_for_every_slot():
    report: dict[str, str] = {}
    services = build_services(force_mock=True, report=report)
    for slot, class_name in MOCK_CLASS_NAMES.items():
        assert type(getattr(services, slot)).__name__ == class_name
        assert report[slot].startswith("mock")


def test_report_records_source_of_every_slot():
    report: dict[str, str] = {}
    build_services(force_mock=True, report=report)
    assert set(report) == set(MOCK_CLASS_NAMES)


# ---------------------------------------------------------------------------
# 探测优先级
# ---------------------------------------------------------------------------

def test_real_factory_beats_mock(monkeypatch):
    instance = GoodCharacterService()
    install_fake_module(
        monkeypatch,
        "nexus_ai.services.characters",
        create_character_service=lambda: instance,
    )
    monkeypatch.setattr(
        bootstrap,
        "SLOTS",
        (
            SlotSpec(
                "characters",
                CharacterService,
                (("nexus_ai.services.characters", "create_character_service"),),
            ),
        ),
    )
    report: dict[str, str] = {}
    services = build_services(use_registry=False, report=report)

    assert services.characters is instance
    assert report["characters"].startswith("real:")


def test_registry_result_is_adopted(monkeypatch):
    """Agent 08 的 runtime.registry 一旦就绪，其装配结果优先。"""
    instance = GoodCharacterService()
    install_fake_module(
        monkeypatch,
        "nexus_ai.runtime.registry",
        build_services=lambda: Services(characters=instance),
    )
    report: dict[str, str] = {}
    services = build_services(report=report)

    assert services.characters is instance
    assert report["characters"] == "registry"


def test_bad_registry_result_is_ignored(monkeypatch):
    install_fake_module(
        monkeypatch, "nexus_ai.runtime.registry", build_services=lambda: {"not": "services"}
    )
    services = build_services()
    assert isinstance(services, Services)
    assert services.characters is not None


# ---------------------------------------------------------------------------
# 兜底路径
# ---------------------------------------------------------------------------

def test_missing_module_falls_back_to_mock(monkeypatch):
    monkeypatch.setattr(
        bootstrap,
        "SLOTS",
        (
            SlotSpec(
                "characters",
                CharacterService,
                (("nexus_ai.services.not_yet_written", "create_character_service"),),
            ),
        ),
    )
    report: dict[str, str] = {}
    services = build_services(use_registry=False, report=report)
    assert type(services.characters).__name__ == "MockCharacterService"
    assert "not-implemented" in report["characters"]


def test_factory_exception_falls_back_to_mock(monkeypatch):
    def boom():
        raise RuntimeError("数据库损坏")

    install_fake_module(monkeypatch, "nexus_ai.services.characters", create_character_service=boom)
    monkeypatch.setattr(
        bootstrap,
        "SLOTS",
        (
            SlotSpec(
                "characters",
                CharacterService,
                (("nexus_ai.services.characters", "create_character_service"),),
            ),
        ),
    )
    report: dict[str, str] = {}
    services = build_services(use_registry=False, report=report)
    assert type(services.characters).__name__ == "MockCharacterService"
    assert "construct-error:RuntimeError" in report["characters"]


def test_module_level_error_falls_back_to_mock(monkeypatch, tmp_path):
    (tmp_path / "boom_module.py").write_text("raise RuntimeError('导入期爆炸')", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(
        bootstrap,
        "SLOTS",
        (SlotSpec("chat", ChatService, (("boom_module", "create_chat_service"),)),),
    )
    report: dict[str, str] = {}
    services = build_services(use_registry=False, report=report)
    assert type(services.chat).__name__ == "MockChatService"
    assert "import-error:RuntimeError" in report["chat"]


def test_missing_third_party_dependency_is_reported_as_such(monkeypatch, tmp_path):
    """代码写了但环境没装库 → 必须报 missing-dependency（要人修），而非静默。"""
    (tmp_path / "dep_module.py").write_text(
        "import definitely_not_installed_pkg_xyz\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(
        bootstrap,
        "SLOTS",
        (SlotSpec("chat", ChatService, (("dep_module", "create_chat_service"),)),),
    )
    report: dict[str, str] = {}
    build_services(use_registry=False, report=report)
    assert "missing-dependency" in report["chat"]


def test_protocol_mismatch_falls_back_to_mock(monkeypatch):
    class Incomplete:
        def list_characters(self):
            return []

    install_fake_module(
        monkeypatch,
        "nexus_ai.services.characters",
        create_character_service=lambda: Incomplete(),
    )
    monkeypatch.setattr(
        bootstrap,
        "SLOTS",
        (
            SlotSpec(
                "characters",
                CharacterService,
                (("nexus_ai.services.characters", "create_character_service"),),
            ),
        ),
    )
    report: dict[str, str] = {}
    services = build_services(use_registry=False, report=report)
    assert type(services.characters).__name__ == "MockCharacterService"
    assert "protocol-mismatch" in report["characters"]


# ---------------------------------------------------------------------------
# 摘要与释放
# ---------------------------------------------------------------------------

def test_describe_services_lists_every_slot():
    report: dict[str, str] = {}
    services = build_services(force_mock=True, report=report)
    summary = describe_services(services, report)
    for slot in MOCK_CLASS_NAMES:
        assert slot in summary


def test_shutdown_services_calls_shutdown(monkeypatch):
    class Closable:
        closed = False

        def shutdown(self):
            Closable.closed = True

    service = Closable()
    monkeypatch.setattr(
        bootstrap, "SLOTS", (SlotSpec("settings", SettingsService, ()),)
    )
    services = Services(settings=service)
    shutdown_services(services)
    assert Closable.closed is True


def test_shutdown_services_swallows_errors(monkeypatch):
    class Exploding:
        def shutdown(self):
            raise RuntimeError("关闭失败")

    monkeypatch.setattr(
        bootstrap, "SLOTS", (SlotSpec("settings", SettingsService, ()),)
    )
    shutdown_services(Services(settings=Exploding()))  # 不应抛出


def test_shutdown_services_accepts_none():
    shutdown_services(None)  # 不应抛出


# ---------------------------------------------------------------------------
# 启动参数
# ---------------------------------------------------------------------------

def test_main_parses_own_args_and_passes_qt_args_through():
    from main import parse_args

    args, qt_args = parse_args(["--mock", "--log-level", "DEBUG", "-style", "fusion"])
    assert args.mock is True
    assert args.log_level == "DEBUG"
    assert qt_args == ["-style", "fusion"]


def test_main_version_exits_zero():
    from main import parse_args

    with pytest.raises(SystemExit) as excinfo:
        parse_args(["--version"])
    assert excinfo.value.code == 0
