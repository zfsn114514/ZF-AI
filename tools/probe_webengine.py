"""Qt WebEngine 诊断：抓控制台消息与关键 DOM 状态。"""
from __future__ import annotations

import json
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --no-sandbox")

from PySide6.QtCore import QTimer, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

PROBE = r"""
(() => {
  const app = document.getElementById('app');
  const view = document.getElementById('view');
  const rail = document.getElementById('rail');
  const rect = (node) => {
    if (!node) return null;
    const r = node.getBoundingClientRect();
    const s = getComputedStyle(node);
    return {w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.x),
            opacity: s.opacity, visibility: s.visibility, display: s.display,
            color: s.color, bg: s.backgroundColor};
  };
  return {
    title: document.title,
    boot: !!document.getElementById('boot'),
    bodyText: (document.body.innerText || '').slice(0, 300),
    viewText: (view?.innerText || '').slice(0, 300),
    app: rect(app), rail: rect(rail), view: rect(view),
    hash: location.hash,
  };
})()
"""


class Page(QWebEnginePage):
    def javaScriptConsoleMessage(self, level, message, line, source):  # noqa: N802
        print(f"[console:{level}] {source}:{line} {message}", flush=True)


def main() -> int:
    url = sys.argv[1]
    app = QApplication(sys.argv[:1])
    view = QWebEngineView()
    page = Page(view)
    view.setPage(page)
    view.resize(1440, 900)
    view.show()

    def dump() -> None:
        page.runJavaScript(PROBE, lambda result: (print("PROBE", json.dumps(result, ensure_ascii=False), flush=True), app.quit()))

    view.loadFinished.connect(lambda ok: (print("loadFinished", ok, flush=True), QTimer.singleShot(3500, dump)))
    view.load(QUrl(url))
    QTimer.singleShot(30000, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
