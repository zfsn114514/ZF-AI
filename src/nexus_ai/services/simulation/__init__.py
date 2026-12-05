"""虚拟时间服务（Agent 04，V2）。

对外入口::

    from nexus_ai.services.simulation import create_simulation_service

    sim = create_simulation_service()
    now = sim.now("char-lin")          # 角色当前的虚拟时间
    sim.advance("char-lin", 3600)      # 手动推进 1 小时
    events = sim.list_events("char-lin")
"""
from .models import SimClock, SimEvent
from .repository import (
    InMemorySimClockRepository,
    InMemorySimEventRepository,
    JsonFileSimulationRepository,
    SimClockRepository,
    SimEventRepository,
    new_event_id,
)
from .service import (
    ACTIVITIES,
    DEFAULT_SPEED,
    SimulationService,
    create_simulation_service,
    default_data_dir,
)

__all__ = [
    "SimulationService",
    "SimClock",
    "SimEvent",
    "SimClockRepository",
    "SimEventRepository",
    "InMemorySimClockRepository",
    "InMemorySimEventRepository",
    "JsonFileSimulationRepository",
    "create_simulation_service",
    "default_data_dir",
    "ACTIVITIES",
    "DEFAULT_SPEED",
    "new_event_id",
]
