"""虚拟时间的数据模型。

``SimEvent`` 由 ``nexus_ai.core.models`` 统一提供（共享数据类），
本模块只保留虚拟时钟 ``SimClock``。
"""
from __future__ import annotations

from dataclasses import dataclass

from nexus_ai.core.models import SimEvent

__all__ = ["SimClock", "SimEvent"]


@dataclass
class SimClock:
    """某角色的虚拟时钟。

    Attributes:
        character_id: 角色 id。
        virtual_now: 当前虚拟时间（ISO 字符串）。
        last_real_time: 上次推进时的真实时间（ISO 字符串），
            用于离线推进（软件关闭期间的真实时间差）。
        speed: 时间流速倍率（1.0 = 与真实时间同速）。
        last_event_hour: 已生成事件的最后一个虚拟小时序号（epoch 小时），
            保证同一小时不会重复生成事件。
    """

    character_id: str
    virtual_now: str = ""
    last_real_time: str = ""
    speed: float = 1.0
    last_event_hour: int = -1
