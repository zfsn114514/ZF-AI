"""截图新版网页界面：输入栏麦克风 + 旁白样式。

用法：python tools/shot_new_ui.py [端口]
前提：本地服务已在跑（python main.py --serve-web）。
输出：新界面_旁白.png（整页）、新界面_麦克风.png（输入栏特写）
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --no-sandbox")

from PySide6.QtCore import QTimer, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8777
WIDTH, HEIGHT = 1440, 900

# 往消息流里补三段演示内容：旁白 + 台词 + 旁白，验证真实 CSS 下的观感
DEMO = """
(() => {
  const stream = document.querySelector('.stream');
  if (!stream) return 'no-stream';
  const add = (html) => stream.insertAdjacentHTML('beforeend', html);
  add('<div class="msg msg--narration"><div class="narration">（她趴在桌边，手指绕着发梢转了一圈，抬眼看向你）</div></div>');
  add('<div class="msg msg--ai"><div class="msg__avatar avatar avatar--sm" style="background:linear-gradient(135deg,#7cb2ff,#b28dff)">Z</div><div class="msg__body"><div class="msg__who"><b>Z酱</b><span>现在</span></div><div class="msg__bubble">你来啦。今天怎么这么晚？我一直在等你。</div><div class="msg__ops"><button>复制</button><button>朗读</button></div></div></div>');
  add('<div class="msg msg--narration"><div class="narration">（把杯子往你那边推了推）</div></div>');
  return 'ok';
})()
"""


def main() -> int:
    app = QApplication(sys.argv[:1])
    view = QWebEngineView()
    view.resize(WIDTH, HEIGHT)
    view.move(40, 40)
    view.show()

    def after_demo(result) -> None:
        print("demo:", result, flush=True)
        QTimer.singleShot(900, shoot)

    def shoot() -> None:
        pix = view.grab()
        pix.save("新界面_旁白.png")
        crop = pix.copy(0, HEIGHT - 190, WIDTH, 190)
        crop.save("新界面_麦克风.png")
        print("saved", pix.width(), pix.height(), flush=True)
        app.quit()

    def loaded(ok: bool) -> None:
        print("loadFinished", ok, flush=True)
        if not ok:
            app.quit()
            return
        QTimer.singleShot(8000, lambda: view.page().runJavaScript(DEMO, after_demo))

    view.loadFinished.connect(loaded)
    view.load(QUrl(f"http://127.0.0.1:{PORT}/app?v=shot1220"))
    QTimer.singleShot(30000, app.quit)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

