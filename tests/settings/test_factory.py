"""工厂、路径接线与协议兼容性测试（V0.2 重点：NEXUS_AI_HOME 必须生效）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from nexus_ai.services.settings import (
    RepositoryBackend,
    create_settings_service,
    default_settings_path,
)
from nexus_ai.ui.viewmodels.interfaces import SettingsService


class TestPathWiring:
    def test_nexus_ai_home_is_honored(self, data_dir):
        """P1：设置文件必须落在 core.config 决定的数据目录。"""
        svc = create_settings_service()
        try:
            path = Path(svc._backend.path)
            assert "nexus_test" in str(path) or str(data_dir) in str(path)
            assert path.name == "settings.json"
            assert path.parent == Path(data_dir)
        finally:
            svc.close()

    def test_default_settings_path_uses_core_config(self, data_dir):
        assert default_settings_path() == Path(data_dir) / "settings.json"

    def test_legacy_env_var_still_supported(self, tmp_root, monkeypatch):
        """老用户可能设过 NEXUS_AI_DATA_DIR，仍需可用。"""
        monkeypatch.delenv("NEXUS_AI_HOME", raising=False)
        monkeypatch.setenv("NEXUS_AI_DATA_DIR", str(tmp_root / "legacy"))
        assert default_settings_path() == Path(tmp_root / "legacy") / "settings.json"

    def test_nexus_ai_home_wins_over_legacy_var(self, tmp_root, monkeypatch):
        monkeypatch.setenv("NEXUS_AI_HOME", str(tmp_root / "home"))
        monkeypatch.setenv("NEXUS_AI_DATA_DIR", str(tmp_root / "legacy"))
        assert default_settings_path() == Path(tmp_root / "home") / "settings.json"

    def test_data_dir_argument_override(self, tmp_root, monkeypatch):
        monkeypatch.delenv("NEXUS_AI_HOME", raising=False)
        svc = create_settings_service(data_dir=str(tmp_root), prefer_repository=False)
        try:
            svc.set("voice.auto_tts", True)
            svc.flush()
            assert (tmp_root / "settings.json").exists()
        finally:
            svc.close()

    def test_path_isolated_between_services(self, tmp_root, monkeypatch):
        """两个不同数据目录的服务互不干扰（测试隔离彻底）。"""
        home_a = tmp_root / "a"
        home_b = tmp_root / "b"
        monkeypatch.setenv("NEXUS_AI_HOME", str(home_a))
        svc_a = create_settings_service(prefer_repository=False)
        svc_a.set("chat.temperature", 1.9)
        svc_a.flush()
        svc_a.close()

        monkeypatch.setenv("NEXUS_AI_HOME", str(home_b))
        svc_b = create_settings_service(prefer_repository=False)
        try:
            assert svc_b.get("chat.temperature") == pytest.approx(0.7)
        finally:
            svc_b.close()


class TestFactory:
    def test_isinstance_settings_service_protocol(self, service):
        """验收标准：实现满足 UI 侧 runtime_checkable 协议。"""
        assert isinstance(service, SettingsService)

    def test_json_backend_by_default(self, data_dir):
        svc = create_settings_service()
        try:
            assert svc.backend_name == "json"
            assert svc.get("ui.theme") == "dark"
        finally:
            svc.close()

    def test_repository_probe_returns_none_or_backend(self, data_dir):
        """探测不得抛异常（Agent 02 未就绪时静默回退）。"""
        from nexus_ai.services.settings import _probe_repository_backend

        backend = _probe_repository_backend()
        assert backend is None or isinstance(backend, RepositoryBackend)

    def test_env_var_switches_to_repository_backend(self, data_dir, monkeypatch):
        monkeypatch.setenv("NEXUS_AI_SETTINGS_BACKEND", "sqlite")
        svc = create_settings_service()
        try:
            # Agent 02 已交付则走仓库；否则自动回退 JSON，均不得抛异常
            assert svc.backend_name in {"repository", "json"}
            assert svc.get("ui.theme") == "dark"
        finally:
            svc.close()


class TestRepositoryBackendAdapter:
    def test_adapter_with_incremental_repo(self):
        """Agent 02 的 SQLiteSettingsRepository 只有 get/set，需按已知键探测。"""

        class FakeSettingsKVRepo:
            def __init__(self):
                self._store = {}

            def get(self, key, default=None):
                return self._store.get(key, default)

            def set(self, key, value):
                self._store[key] = value

        repo = FakeSettingsKVRepo()
        backend = RepositoryBackend(repo)
        assert backend.backend_name == "repository"
        backend.save_all({"ui.theme": "light", "chat.streaming": False})
        assert repo.get("ui.theme") == "light"
        assert backend.load_all()["ui.theme"] == "light"

    def test_adapter_with_bulk_repo(self):
        class BulkRepo:
            def __init__(self):
                self._store = {}

            def get_all(self):
                return dict(self._store)

            def set(self, key, value):
                self._store[key] = value

        repo = BulkRepo()
        backend = RepositoryBackend(repo)
        backend.save_all({"ui.theme": "light", "chat.streaming": False})
        assert backend.load_all() == {"ui.theme": "light", "chat.streaming": False}
