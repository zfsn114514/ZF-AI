"""给设置页的「角色与模型」分组拍一张图，确认逐角色模型下拉的观感。

用法：python tools/shot_settings_roles.py
输出：项目根 设置_角色与模型.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 离屏平台上 Qt 没有字体库，中文会渲染成方块；用真实 windows 平台渲染到屏幕外
os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QGroupBox, QScrollArea  # noqa: E402

from nexus_ai.ui.main_window import MainWindow  # noqa: E402


def main() -> None:
    from bootstrap import build_services  # type: ignore

    app = QApplication(sys.argv)
    window = MainWindow(build_services())
    window.resize(1280, 1040)
    window.move(-3000, -3000)
    window.show()

    def step() -> None:
        window.switch_page(window.PAGE_SETTINGS)
        page = window.settings_page
        scroll = page.findChild(QScrollArea)
        group = page.findChild(QGroupBox, "roleModelGroup")
        if scroll is not None and group is not None:
            app.processEvents()
            bar = scroll.verticalScrollBar()
            bar.setValue(max(0, group.y() - 12))
        QTimer.singleShot(400, grab)

    def grab() -> None:
        path = ROOT / "设置_角色与模型.png"
        window.grab().save(str(path))
        print(path)
        app.quit()

    QTimer.singleShot(700, step)
    app.exec()


if __name__ == "__main__":
    main()
