"""端到端冒烟（服务层）：registry 装配 → 生命周期往返 → 子进程干净退出。

经典 PySide6 界面移除后，原先"离屏建窗口 → 发消息 → 切角色"的用例随
``MainWindow`` / ``ChatViewModel`` 一并删除；与之等价的服务层路径由
``test_default_registry_build_and_lifecycle_roundtrip`` 与子进程生命
周期用例覆盖。真实新界面壳的启动由 ``tests/core/test_smoke_startup.py``
用 ``main.py --smoke-exit`` 覆盖。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from nexus_ai.runtime.registry import ServiceRegistry

SRC = Path(__file__).resolve().parents[2] / "src"


@pytest.mark.integration
def test_default_registry_build_and_lifecycle_roundtrip() -> None:
    """不对交付进度做假设：默认探测装配 + 生命周期往返必须成功。"""
    from nexus_ai.runtime.lifecycle import AppLifecycle

    lc = AppLifecycle(ServiceRegistry())
    services = lc.startup()
    for slot in ("characters", "chat", "providers", "settings", "voice"):
        assert getattr(services, slot) is not None
    lc.shutdown()
    assert lc.state == "shut_down"


_SUBPROCESS_SCRIPT = """\
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys

from PySide6.QtCore import QTimer

from bootstrap import build_services, shutdown_services
from nexus_ai.ui.app import create_application

app = create_application([])
services = build_services(force_mock=True)
for slot in ("characters", "chat", "providers", "settings", "voice"):
    assert getattr(services, slot) is not None

state = {"lifecycle": "running"}


def finish() -> None:
    shutdown_services(services)
    state["lifecycle"] = "shut_down"
    QTimer.singleShot(0, app.quit)


QTimer.singleShot(300, finish)
code = app.exec()
print("exit_code:", code, "lifecycle:", state["lifecycle"])
sys.exit(0 if code == 0 and state["lifecycle"] == "shut_down" else 1)
"""


@pytest.mark.integration
def test_app_exits_cleanly_with_code_zero() -> None:
    """完整启动→关闭子进程冒烟：退出码 0，lifecycle 收敛为 shut_down。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _SUBPROCESS_SCRIPT],
        capture_output=True,
        text=True,
        timeout=90,
        env=env,
        cwd=str(SRC.parent),
    )
    assert proc.returncode == 0, (
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "lifecycle: shut_down" in proc.stdout
