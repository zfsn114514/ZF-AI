"""core 层测试公共配置。

* 强制离屏渲染（无桌面会话也能跑 GUI 冒烟）；
* 把 ``src`` 与仓库根目录加入 ``sys.path``（免安装即可测试）；
* 每个测试把 ``NEXUS_AI_HOME`` 指向临时目录，**绝不写用户的 %APPDATA%**；
* 测试结束后清理本模块安装的日志 handler，避免文件句柄跨测试泄漏。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_SRC = Path(__file__).resolve().parents[2] / "src"
_ROOT = _SRC.parent
for _p in (str(_SRC), str(_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest


@pytest.fixture(autouse=True)
def isolated_app_home(tmp_path, monkeypatch):
    """所有测试的数据目录隔离到 tmp_path。"""
    home = tmp_path / "NexusAI"
    monkeypatch.setenv("NEXUS_AI_HOME", str(home))
    return home


@pytest.fixture(autouse=True)
def clean_logging():
    """每个测试后关闭本模块的日志 handler。"""
    yield
    from nexus_ai.core.logging import shutdown_logging

    shutdown_logging()
