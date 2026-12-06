"""ZF AI 桌面外壳。

界面是网页（``assets/app``），本包只保留三样东西：

* ``web_window``      —— Qt WebEngine 窗口（Tauri 之外的备用外壳）；
* ``app``             —— 创建 QApplication；
* ``viewmodels.interfaces`` —— 业务层与服务层共用的协议 / 数据类。

经典 PySide6 界面（main_window / pages / widgets / dialogs / theme）已在 0.5.3
之后移除，避免同一功能维护两套实现。
"""

__all__ = ["create_application"]


def __getattr__(name: str):
    if name in __all__:
        from nexus_ai.ui import app

        return getattr(app, name)
    raise AttributeError(f"module 'nexus_ai.ui' has no attribute {name!r}")
