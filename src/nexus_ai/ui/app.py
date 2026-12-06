"""应用入口：只负责创建 QApplication。

界面本身是网页（``assets/app``），由 :class:`nexus_ai.ui.web_window.WebShellWindow`
用 Qt WebEngine 承载；这里不再有任何 PySide6 布局代码。
"""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

import nexus_ai
from nexus_ai.core.config import APP_NAME
from nexus_ai.core.icons import app_icon

__all__ = ["create_application"]


def create_application(argv: list[str] | None = None) -> QApplication:
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(nexus_ai.__version__)
    app.setOrganizationName(APP_NAME)
    # 任务栏 / Alt-Tab / 窗口左上角统一用同一个图标
    app.setWindowIcon(app_icon())
    return app
