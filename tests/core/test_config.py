"""``nexus_ai.core.config`` 路径解析测试。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from nexus_ai.core import config


def test_env_home_overrides_data_dir(monkeypatch, tmp_path):
    custom = tmp_path / "custom-home"
    monkeypatch.setenv(config.ENV_HOME, str(custom))
    assert config.resolve_data_dir() == custom.resolve()


def test_explicit_argument_beats_env(monkeypatch, tmp_path):
    monkeypatch.setenv(config.ENV_HOME, str(tmp_path / "from-env"))
    explicit = tmp_path / "from-arg"
    assert config.resolve_data_dir(explicit) == explicit.resolve()


def test_default_dir_is_app_named(monkeypatch, tmp_path):
    monkeypatch.delenv(config.ENV_HOME, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    resolved = config.resolve_data_dir()
    assert resolved.name == config.APP_DIR_NAME
    assert resolved.parent == (tmp_path / "Roaming").resolve()


def test_app_paths_layout(monkeypatch, tmp_path):
    monkeypatch.setenv(config.ENV_HOME, str(tmp_path / "home"))
    paths = config.get_app_paths()
    assert paths.data_dir == (tmp_path / "home").resolve()
    assert paths.logs_dir == paths.data_dir / "logs"
    assert paths.cache_dir == paths.data_dir / "cache"
    assert paths.db_path.name == "nexus.db"
    assert paths.settings_path.name == "settings.json"
    assert paths.log_file == paths.logs_dir / "nexus.log"
    assert paths.log_file.parent.exists() is False  # 只计算，不创建


def test_ensure_dirs_creates_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv(config.ENV_HOME, str(tmp_path / "home"))
    paths = config.ensure_dirs()
    assert paths.logs_dir.is_dir() and paths.cache_dir.is_dir()
    again = config.ensure_dirs(paths)
    assert again == paths
    # 不应创建数据库文件（归 Agent 02 的 Database 负责）
    assert not paths.db_path.exists()


def test_paths_as_dict_is_json_friendly(tmp_path, monkeypatch):
    monkeypatch.setenv(config.ENV_HOME, str(tmp_path / "home"))
    data = config.get_app_paths().as_dict()
    assert set(data) == {
        "data_dir", "logs_dir", "cache_dir", "db_path", "settings_path", "log_file",
    }
    assert all(isinstance(v, str) for v in data.values())
    assert all(Path(v).is_absolute() for v in data.values())


@pytest.mark.skipif(os.name != "nt", reason="仅校验 Windows 布局")
def test_windows_uses_roaming_appdata(monkeypatch, tmp_path):
    monkeypatch.delenv(config.ENV_HOME, raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert config.get_app_paths().data_dir == (tmp_path / "Roaming" / "NexusAI").resolve()
