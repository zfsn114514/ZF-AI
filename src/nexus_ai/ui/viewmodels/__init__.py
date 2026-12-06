"""服务协议与内存 Mock。

经典 PySide6 界面的 ViewModel（chat_vm / character_vm ...）已随界面一起移除，
这里只剩下业务层与服务层共用的两样东西：

* ``interfaces`` —— Service 协议与数据类（服务层实现它们，不做反向依赖）；
* ``mocks``      —— 缺位槽位的内存 Mock（``--mock`` 与打包冒烟使用）。

注意：包初始化不导入 Qt，保证后端 sidecar 只需要 ``interfaces`` 时不会把
PySide6 一起拉进来。
"""
from __future__ import annotations

__all__: list[str] = []
