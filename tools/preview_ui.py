"""本地预览新界面（不启动 Qt 窗口）。

用法::

    python tools/preview_ui.py [端口]

浏览器打开打印出来的地址即可；``/app`` 是新界面，``/`` 仍是手机网页聊天。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from bootstrap import build_services, prepare_runtime, shutdown_services  # noqa: E402
from nexus_ai.services.webchat.server import WebChatServer  # noqa: E402


class _PreviewServer(WebChatServer):
    """强制开启并使用指定端口，不改动用户的 web.* 设置。"""

    def __init__(self, services, port: int) -> None:
        super().__init__(services)
        self._preview_port = port

    def config(self):  # noqa: D102 - 覆盖端口/开关
        cfg = super().config()
        cfg.update(enabled=True, host="127.0.0.1", port=self._preview_port)
        return cfg


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8788
    prepare_runtime()
    services = build_services()
    server = _PreviewServer(services, port)
    if not server.start(force=True):
        print("启动失败：端口可能被占用", server.status())
        return 1
    status = server.status()
    print(f"新界面：http://127.0.0.1:{port}/app")
    print(f"旧网页：{status['local_url']}")
    if status["token_required"]:
        token = server._token  # noqa: SLF001 - 预览脚本需要把口令带进 URL
        print(f"访问口令：{token}")
        print(f"带口令：http://127.0.0.1:{port}/app?token={token}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        shutdown_services(services)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
