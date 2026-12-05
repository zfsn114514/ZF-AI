"""核心基础设施层（Agent 01 所有）。

只包含不依赖任何业务逻辑、也不依赖 Qt 界面控件的东西：

* ``models``   —— 跨层共享数据类（与 UI 契约 ``viewmodels.interfaces`` 同构）
* ``config``   —— 应用数据目录 / 数据库 / 设置文件路径解析
* ``logging``  —— 统一日志（控制台 + 滚动文件）

依赖方向：``core`` ← 其它一切；``core`` 只允许依赖标准库。
"""
from __future__ import annotations

__all__ = ["config", "logging", "models"]
