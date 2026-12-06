"""启动冒烟：服务装配 + 新界面壳真实启动。

经典 ``MainWindow`` 已删除，这里改为两条真实路径：

1. ``build_services(force_mock=True)`` 能装出可用槽位，``create_application``
   与 ``WebShellWindow`` 可导入（不实例化 WebEngine，避免无头环境抖动）；
2. 子进程真实执行 ``python main.py --mock --smoke-exit 2``，断言进程以
   0 退出——这正是用户双击启动时走的路径。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from bootstrap import build_services

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


@pytest.mark.gui
def test_services_assemble_and_new_shell_available(qapp) -> None:
    from nexus_ai.ui.app import create_application
    from nexus_ai.ui.web_window import WebShellWindow

    services = build_services(force_mock=True)
    assert sum(1 for v in vars(services).values() if v is not None) > 0
    assert callable(create_application)
    assert hasattr(WebShellWindow, "show")


@pytest.mark.gui
def test_main_py_starts_and_exits_cleanly() -> None:
    """``python main.py --mock --smoke-exit 2`` 走完整新界面启动链路，2 秒后自行退出。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env.pop("QT_QPA_PLATFORM", None)  # 用真实平台插件，等同用户双击
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "main.py", "--mock", "--smoke-exit", "2"],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        cwd=str(ROOT),
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
