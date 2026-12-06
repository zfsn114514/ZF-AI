"""用 Qt WebEngine 渲染新界面并截图，验证真实桌面内核里的效果。

用法：python tools/grab_webengine.py <url> <out.png> [宽] [高]
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --no-sandbox")

from PySide6.QtCore import QTimer, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402


def main() -> int:
    url = sys.argv[1]
    out = sys.argv[2]
    width = int(sys.argv[3]) if len(sys.argv) > 3 else 1440
    height = int(sys.argv[4]) if len(sys.argv) > 4 else 900

    app = QApplication(sys.argv[:1])
    view = QWebEngineView()
    view.resize(width, height)
    # 移到屏幕外：不打扰用户，但保留真实窗口平台（offscreen 下 WebEngine 只画黑底）
    view.move(-3200, -3200)
    view.show()

    def shot() -> None:
        pixmap = view.grab()
        ok = pixmap.save(out)
        print(f"grabbed {pixmap.width()}x{pixmap.height()} saved={ok} -> {out}")
        app.quit()

    view.loadFinished.connect(lambda ok: (print("loadFinished", ok), QTimer.singleShot(3000, shot)))
    view.load(QUrl(url))
    QTimer.singleShot(30000, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
