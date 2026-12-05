"""用内嵌浏览器（Qt WebEngine）承载新界面。

Tauri 是首选外壳；这个窗口让没有 Rust 工具链的机器也能直接看到同一份 UI。
"""
from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QMainWindow

from nexus_ai.services.webchat.server import WebChatServer

logger = logging.getLogger(__name__)

__all__ = ["WebShellWindow"]


class WebShellWindow(QMainWindow):
    """无边框装饰的深色窗口，只负责显示本地页面。"""

    def __init__(self, services: Any, *, port: int | None = None) -> None:
        super().__init__()
        self.setWindowTitle("ZF AI")
        self.resize(1440, 900)
        self.setMinimumSize(1024, 680)
        self.setStyleSheet("background:#05060a;")

        self._server = WebChatServer(services, port=port)
        self._view = QWebEngineView(self)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        page = self._view.page()
        if page is not None:
            page.setBackgroundColor(QColor("#05060a"))
        self.setCentralWidget(self._view)

    # ------------------------------------------------------------------
    def start_web_server(self) -> bool:
        if self._server.running:
            return True
        if not self._server.start(force=True):
            logger.error("新界面服务启动失败：%s", self._server.status().get("error"))
            return False
        url = self._server.app_url()
        logger.info("新界面入口：%s", url)
        self._view.load(QUrl(url))
        return True

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 约定
        try:
            self._server.stop()
        except Exception:  # noqa: BLE001 - 退出路径不得抛异常
            logger.debug("关闭新界面服务时出错", exc_info=True)
        super().closeEvent(event)
