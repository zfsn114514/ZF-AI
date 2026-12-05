"""启动冒烟：用 ``bootstrap`` 的装配产物真实拉起主窗口（离屏渲染）。

对应验收标准 2「``python main.py`` 能启动窗口（此时业务槽位为 Mock）」，
把"人肉双击"固化成可重复执行的测试。
"""
from __future__ import annotations

import pytest

from bootstrap import build_services


@pytest.mark.gui
def test_window_starts_with_bootstrap_services(qtbot):
    from nexus_ai.ui.app import create_main_window

    services = build_services(force_mock=True)
    window = create_main_window(services=services)
    qtbot.addWidget(window)
    window.show()

    qtbot.waitUntil(lambda: bool(window.character_vm.characters), timeout=8000)

    assert window.isVisible()
    assert window.windowTitle() == "ZF AI"
    assert len(window.character_vm.characters) > 0


@pytest.mark.gui
def test_window_can_be_closed_cleanly(qtbot):
    from nexus_ai.ui.app import create_main_window

    services = build_services(force_mock=True)
    window = create_main_window(services=services)
    qtbot.addWidget(window)
    window.show()
    window.close()
    assert not window.isVisible()
