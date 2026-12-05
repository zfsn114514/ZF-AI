"""ViewModel 层：UI 与 Service 之间唯一的桥梁。

* ViewModel 是 QObject，把 Service 的线程回调 marshal 成 Qt 信号（自动队列
  连接保证槽函数在 GUI 线程执行）。
* 所有视图只读 ViewModel 的信号与状态，不直接接触 Service 实现。

注意：这里**不在包初始化时导入 Qt ViewModel**。后端 sidecar（Tauri）只需要
``interfaces`` 里的 Service 协议，不应因为 ``import nexus_ai.ui.viewmodels``
而把 PySide6 一起拉进来。
"""
from __future__ import annotations

__all__ = [
    "ChatViewModel",
    "CharacterViewModel",
    "ProviderViewModel",
    "SettingsViewModel",
]

_LAZY = {
    "ChatViewModel": ("nexus_ai.ui.viewmodels.chat_vm", "ChatViewModel"),
    "CharacterViewModel": ("nexus_ai.ui.viewmodels.character_vm", "CharacterViewModel"),
    "ProviderViewModel": ("nexus_ai.ui.viewmodels.provider_vm", "ProviderViewModel"),
    "SettingsViewModel": ("nexus_ai.ui.viewmodels.settings_vm", "SettingsViewModel"),
}


def __getattr__(name: str):
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module 'nexus_ai.ui.viewmodels' has no attribute {name!r}")
    from importlib import import_module

    module = import_module(target[0])
    return getattr(module, target[1])
