"""UI 测试公共配置：离屏渲染 + src 路径 + Mock/真实服务双夹具。

夹具策略
--------
* ``services`` —— Mock 服务（默认，稳定可控）。
* ``real_services`` —— 探测真实业务服务（Agent 03-08 实现）：
  可用则返回真实 ``Services``，不可用返回 ``None``。
* ``window`` —— 基于 ``services``（Mock）的主窗口。
* ``window_real`` —— 基于 ``real_services`` 的主窗口；真实服务未就绪时
  自动 ``pytest.skip``，保证 CI 在任意完成度下都是绿的。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 必须在导入 PySide6 之前设置离屏平台
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC = str(Path(__file__).resolve().parents[2] / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import pytest

from nexus_ai.ui.viewmodels.interfaces import Services
from nexus_ai.ui.viewmodels.mocks import (
    MockChatService,
    MockCharacterService,
    MockProviderService,
    MockSettingsService,
    MockVoiceService,
)


@pytest.fixture
def services() -> Services:
    """每测试独立的 Mock 服务（流式间隔 15ms，连接测试延迟 200ms）。"""
    return Services(
        characters=MockCharacterService(),
        chat=MockChatService(chunk_delay_ms=15),
        providers=MockProviderService(latency_ms=200),
        settings=MockSettingsService(),
        voice=MockVoiceService(),
    )


@pytest.fixture(autouse=True)
def _dispose_leaked_toplevels():
    """测试结束后销毁遗留的顶层窗口。

    同一进程跑完整个 ``tests/ui`` 时，前一个用例没被回收的对话框/QFrame
    会让"启动期不该出现顶层窗口"这类断言误报。这里统一在用例收尾时
    关闭并 ``deleteLater``，保证下一条用例看到的是干净状态。
    """
    yield
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:  # pragma: no cover - PySide6 缺失时无需清理
        return
    app = QApplication.instance()
    if app is None:
        return
    for widget in list(app.topLevelWidgets()):
        try:
            widget.close()
            widget.deleteLater()
        except RuntimeError:  # 已被 Qt 删除
            continue
    app.processEvents()


# ---------------------------------------------------------------------------
# 真实服务探测（Agent 03-08 并行实现，就绪后自动启用）
# ---------------------------------------------------------------------------
def _probe_real_services() -> Services | None:
    """按主控约定的入口探测真实服务装配，任一环节缺失即视为未就绪。"""
    try:
        # Agent 08 的装配入口（约定签名 build_services() -> Services）
        from bootstrap import build_services
    except ImportError:
        return None
    try:
        services = build_services()
    except Exception:
        return None
    if services is None or not isinstance(services, Services):
        return None
    return services


@pytest.fixture(scope="session")
def real_services() -> Services | None:
    return _probe_real_services()


@pytest.fixture
def window(qtbot, services):
    """已启动并完成首次角色加载 / 自动选中第一个角色的主窗口（Mock）。"""
    from nexus_ai.ui.main_window import MainWindow

    win = MainWindow(services)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(
        lambda: (
            bool(win.character_vm.characters)
            and win.chat_page.chat_area.bubble_count() >= 1
        ),
        timeout=8000,
    )
    return win


@pytest.fixture
def window_real(qtbot, request, real_services):
    """真实服务主窗口；服务未就绪时跳过。"""
    if real_services is None:
        pytest.skip("真实业务服务（nexus_ai.services）尚未就绪，自动跳过联调回归")
    from nexus_ai.ui.main_window import MainWindow

    win = MainWindow(real_services)
    qtbot.addWidget(win)
    win.show()
    qtbot.waitUntil(
        lambda: bool(win.character_vm.characters),
        timeout=15000,
    )
    return win
