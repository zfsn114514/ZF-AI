"""ZF AI 桌面 UI 包（Agent 09 负责）。

本包只包含界面层（widgets / pages / dialogs / viewmodels / theme / app）。
UI 与业务层（Service、数据库、Provider、聊天引擎）的唯一交互方式是
``viewmodels.interfaces`` 中定义的 Service 协议，由主控在启动时注入真实实现；
未注入时使用 ``viewmodels.mocks`` 中的内存 Mock 便于开发与预览。

注意：这里不做顶层导入，避免 ``python -m nexus_ai.ui.app`` 时的模块重复
导入警告；通过 ``__getattr__`` 惰性导出应用入口。
"""

__all__ = ["create_main_window", "create_application", "run_app"]


def __getattr__(name: str):
    if name in __all__:
        from nexus_ai.ui import app

        return getattr(app, name)
    raise AttributeError(f"module 'nexus_ai.ui' has no attribute {name!r}")

