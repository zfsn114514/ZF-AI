"""ZF AI —— Windows 桌面 AI 角色交互软件。

包结构（详见 ``docs/architecture.md``）::

    nexus_ai/
    ├── core/            # 本包：共享数据类、配置路径、日志（Agent 01）
    ├── ui/              # 界面层（Agent 09，业务层禁止反向依赖）
    ├── db/              # 持久层（Agent 02）
    ├── services/        # 业务服务（Agent 03~07）
    └── runtime/         # 装配与生命周期（Agent 08）

设计铁律
--------
1. ``core`` 是最底层：只依赖标准库，**不得** import ``ui`` / ``services`` / ``db``。
2. 业务层（``db`` / ``services`` / ``runtime``）**不得**反向依赖 ``ui``；
   唯一例外是 ``nexus_ai.ui.viewmodels.interfaces`` 中的**协议与数据类**
   （它是接口契约，不含任何 Qt 代码）。
3. 界面与业务之间只通过 ``Services`` 注入结构通信，见 ``bootstrap.py``。
"""
from __future__ import annotations

__version__ = "0.5.3"

__all__ = ["__version__"]



