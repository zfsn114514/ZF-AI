"""应用入口组装（供主控调用）。

主控的 main.py / bootstrap.py 只需要：

    from nexus_ai.ui import create_main_window
    window = create_main_window(services=real_services)  # 不传则使用 Mock
    window.show()

开发预览可直接运行本模块：

    PYTHONPATH=src python -m nexus_ai.ui.app
"""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

import nexus_ai
from nexus_ai.core.config import APP_NAME
from nexus_ai.core.icons import app_icon
from nexus_ai.ui.main_window import MainWindow
from nexus_ai.ui.theme import build_qss
from nexus_ai.ui.viewmodels.interfaces import Services
from nexus_ai.ui.viewmodels.mocks import (
    MockChatService,
    MockCharacterService,
    MockProviderService,
    MockSettingsService,
    MockVoiceService,
)


def build_mock_services() -> Services:
    """开发 / 预览用的 Mock 服务集合。"""
    return Services(
        characters=MockCharacterService(),
        chat=MockChatService(),
        providers=MockProviderService(),
        settings=MockSettingsService(),
        voice=MockVoiceService(),
    )


def create_application(argv: list[str] | None = None) -> QApplication:
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(nexus_ai.__version__)
    app.setOrganizationName(APP_NAME)
    # 任务栏 / Alt-Tab / 窗口左上角统一用同一个图标
    app.setWindowIcon(app_icon())
    app.setStyleSheet(build_qss())
    return app


def create_main_window(services: Services | None = None) -> MainWindow:
    """创建主窗口。services 为 None 时使用 Mock 服务（开发预览）。"""
    if services is None:
        services = build_mock_services()
    return MainWindow(services)


def run_app() -> int:
    app = create_application()
    window = create_main_window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(run_app())
