"""PyInstaller sidecar 入口：只用于 Tauri 打包的后端进程。

与 ``packaging/entry_point.py`` 的区别：
* 这里不打 PySide6 / 经典界面，只保留 HTTP 服务需要的依赖；
* Tauri 会以 ``nexus-backend.exe --serve-web --web-port 8777`` 启动它。
"""
from __future__ import annotations

import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    _ROOT = Path(__file__).resolve().parent.parent
    for _path in (str(_ROOT), str(_ROOT / "src")):
        if _path not in sys.path and Path(_path).is_dir():
            sys.path.insert(0, _path)

from main import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
