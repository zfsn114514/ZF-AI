"""服务行为测试：默认值、持久化、损坏恢复、get 修正、V0.2 无异常语义。"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from nexus_ai.services.settings import JsonFileBackend, SettingsServiceImpl


class TestGetDefaults:
    def test_all_ui_keys_return_defaults_on_fresh_service(self, service):
        assert service.get("ui.theme") == "dark"
        assert service.get("chat.temperature") == pytest.approx(0.7)
        assert service.get("chat.max_tokens") == 2048
        assert service.get("chat.streaming") is True
        assert service.get("voice.enabled") is True
        assert service.get("voice.auto_tts") is True

    def test_v02_keys_return_defaults(self, service):
        assert service.get("memory.auto_extract") is True
        assert service.get("memory.extract_limit") == 5
        assert service.get("memory.inject_max_items") == 8
        assert service.get("memory.inject_budget_tokens") == 1200
        assert service.get("memory.min_importance") == pytest.approx(0.3)
        assert service.get("relationship.enabled") is True
        assert service.get("relationship.sensitivity") == pytest.approx(1.0)
        assert service.get("simulation.enabled") is True
        assert service.get("simulation.speed") == pytest.approx(1.0)
        assert service.get("journal.auto_generate") is True
        assert service.get("proactive.enabled") is False
        assert service.get("proactive.max_per_day") == 3
        assert service.get("proactive.quiet_hours") == "23:00-08:00"
        assert service.get("chat.history_turns") == 12

    def test_caller_default_respected_for_unknown_key(self, service):
        assert service.get("no.such.key") is None
        assert service.get("no.such.key", "fallback") == "fallback"

    def test_unknown_key_set_is_allowed_with_warning(self, service, caplog):
        with caplog.at_level(logging.WARNING):
            service.set("agent.experimental", 42)
        assert service.get("agent.experimental") == 42
        assert any("agent.experimental" in r.message for r in caplog.records)


class TestSetSemantics:
    def test_set_get_roundtrip(self, service):
        service.set("chat.temperature", 1.2)
        service.set("ui.theme", "light")
        assert service.get("chat.temperature") == pytest.approx(1.2)
        assert service.get("ui.theme") == "light"

    def test_out_of_range_clamped_on_set(self, service):
        service.set("chat.temperature", 5.0)
        assert service.get("chat.temperature") == pytest.approx(2.0)

    def test_v02_out_of_range_clamped(self, service):
        service.set("memory.inject_max_items", 99)
        assert service.get("memory.inject_max_items") == 30

    def test_wrong_type_never_raises(self, service):
        """V0.2：校验失败不抛异常给 UI，回退默认值并打日志。"""
        service.set("chat.max_tokens", 1024)
        service.set("chat.max_tokens", "many")  # 不抛异常
        assert service.get("chat.max_tokens") == 2048  # 回退默认值

    def test_bool_normalization_on_set(self, service):
        service.set("memory.auto_extract", "false")
        assert service.get("memory.auto_extract") is False
        service.set("memory.auto_extract", 1)
        assert service.get("memory.auto_extract") is True

    def test_invalid_quiet_hours_falls_back(self, service):
        service.set("proactive.quiet_hours", "not-a-range")
        assert service.get("proactive.quiet_hours") == "23:00-08:00"

    def test_none_resets_to_schema_default(self, service):
        service.set("chat.temperature", 1.9)
        service.set("chat.temperature", None)
        assert service.get("chat.temperature") == pytest.approx(0.7)

    def test_all_settings_contains_every_key(self, service):
        values = service.all_settings()
        assert "memory.auto_extract" in values
        assert "proactive.quiet_hours" in values
        assert values["chat.history_turns"] == 12


class TestSetAndPersist:
    def test_persists_across_reinstantiation(self, data_dir, service):
        """set → 重启进程（重新实例化）→ get 值保持。"""
        service.set("chat.temperature", 1.1)
        service.set("voice.auto_tts", True)
        service.set("ui.theme", "light")
        service.set("memory.inject_max_items", 12)
        service.flush()
        service.close()

        revived = SettingsServiceImpl(
            JsonFileBackend(Path(data_dir) / "settings.json"),
        )
        try:
            assert revived.get("chat.temperature") == pytest.approx(1.1)
            assert revived.get("voice.auto_tts") is True
            assert revived.get("ui.theme") == "light"
            assert revived.get("memory.inject_max_items") == 12
        finally:
            revived.close()

    def test_async_flush_eventually_persists(self, data_dir):
        """不显式 flush：后台防抖线程最终也要落盘（close 时兜底）。"""
        svc = SettingsServiceImpl(JsonFileBackend(Path(data_dir) / "settings.json"))
        svc.set("chat.streaming", False)
        svc.close()  # close 内部 flush
        revived = SettingsServiceImpl(
            JsonFileBackend(Path(data_dir) / "settings.json"),
        )
        try:
            assert revived.get("chat.streaming") is False
        finally:
            revived.close()


class TestCorruptedFile:
    def test_corrupted_json_recovers_to_defaults(self, data_dir, caplog):
        """损坏的 JSON 自动恢复为默认，且原文件有备份。"""
        path = Path(data_dir) / "settings.json"
        path.write_text("{ this is not json !!!", encoding="utf-8")
        with caplog.at_level(logging.WARNING):
            svc = SettingsServiceImpl(JsonFileBackend(path))
        try:
            assert svc.get("ui.theme") == "dark"
            assert svc.get("chat.temperature") == pytest.approx(0.7)
            assert svc.get("memory.inject_max_items") == 8
            assert any("损坏" in r.message for r in caplog.records)
            assert path.with_suffix(".json.corrupt").exists()
        finally:
            svc.close()

    def test_non_dict_json_recovers_to_defaults(self, data_dir):
        path = Path(data_dir) / "settings.json"
        path.write_text("[1, 2, 3]", encoding="utf-8")
        svc = SettingsServiceImpl(JsonFileBackend(path))
        try:
            assert svc.get("voice.enabled") is True
        finally:
            svc.close()

    def test_wrong_typed_stored_value_corrected_on_get(self, data_dir, caplog):
        """get 时做 schema 修正：类型不对自动回默认值并打日志。"""
        path = Path(data_dir) / "settings.json"
        path.write_text(
            json.dumps({"chat.temperature": "very hot", "chat.max_tokens": True}),
            encoding="utf-8",
        )
        with caplog.at_level(logging.WARNING):
            svc = SettingsServiceImpl(JsonFileBackend(path))
        try:
            assert svc.get("chat.temperature") == pytest.approx(0.7)
            assert svc.get("chat.max_tokens") == 2048
            assert any("回退默认值" in r.message for r in caplog.records)
        finally:
            svc.close()
