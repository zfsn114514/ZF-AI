"""设置服务测试公共配置：src 路径 + 隔离数据目录。

V0.2 起统一用 ``NEXUS_AI_HOME`` 隔离（core.config 的唯一注入手段），
确保测试之间与用户真实数据互不污染。

隔离目录用 ``tempfile.mkdtemp`` 自建（不依赖 pytest 的 ``tmp_path``）：
项目固定 ``--basetemp=.pytest_tmp``，其目录回收在受限环境下不可靠。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

SRC = str(Path(__file__).resolve().parents[2] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from nexus_ai.services.settings import (  # noqa: E402
    JsonFileBackend,
    SettingsServiceImpl,
    create_settings_service,
)


@pytest.fixture()
def data_dir(monkeypatch) -> Path:
    """每个测试独立的数据目录（NEXUS_AI_HOME 统一重定向）。"""
    root = Path(tempfile.mkdtemp(prefix="nexus-settings-test-"))
    monkeypatch.setenv("NEXUS_AI_HOME", str(root))
    monkeypatch.delenv("NEXUS_AI_DATA_DIR", raising=False)
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def tmp_root() -> Path:
    """独立的临时目录（不依赖 pytest tmp_path 机制）。"""
    root = Path(tempfile.mkdtemp(prefix="nexus-settings-tmp-"))
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def service(data_dir) -> SettingsServiceImpl:
    """JSON 后端设置服务（测试结束强制落盘并关闭）。"""
    svc = create_settings_service(prefer_repository=False)
    yield svc
    svc.close()


@pytest.fixture()
def json_backend(data_dir) -> JsonFileBackend:
    return JsonFileBackend(Path(data_dir) / "settings.json")
