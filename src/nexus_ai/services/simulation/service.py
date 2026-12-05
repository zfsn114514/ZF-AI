"""SimulationService：角色的虚拟时间与生活事件（ADR-05）。

离线推进算法
------------
::

    elapsed_real = real_now - clock.last_real_time
    virtual_now  = clock.virtual_now + elapsed_real * clock.speed
    # 推进后立即 upsert 回库

因此关掉软件 3 小时再打开，``now()`` 返回的时间比关闭时晚 3 小时（speed=1.0）。

事件生成（确定性、不依赖模型）
------------------------------
* 每推进 1 小时最多生成 1 条事件；
* 事件从活动池按 ``sha256(character_id:小时序号)`` 选取 —— **同一角色同一
  小时结果稳定，不同角色不同**（注意不能用内置 ``hash()``：字符串哈希
  带进程随机盐，跨进程不稳定）。
"""
from __future__ import annotations

import hashlib
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import SimClock, SimEvent
from .repository import (
    InMemorySimClockRepository,
    InMemorySimEventRepository,
    JsonFileSimulationRepository,
    SimClockRepository,
    SimEventRepository,
    new_event_id,
)

_logger = logging.getLogger(__name__)

__all__ = [
    "SimulationService",
    "create_simulation_service",
    "ACTIVITIES",
    "DEFAULT_SPEED",
    "default_data_dir",
]

#: 默认时间流速（1.0 = 与真实时间同速）
DEFAULT_SPEED = 1.0

#: 活动池（角色没有在"做什么"时的生活碎片）
ACTIVITIES: tuple[str, ...] = (
    "在整理花材",
    "泡了杯茶",
    "翻了会儿书",
    "望着窗外发呆",
    "在阳台上浇了浇花",
    "把桌面收拾了一遍",
    "听了一会儿雨声",
    "在厨房煮了点东西",
    "把昨天没看完的一页补完了",
    "对着镜子发了会儿呆",
)

#: 事件文本模板（``{activity}`` 为活动池条目）
_EVENT_TEMPLATE = "{activity}。"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(value: str) -> datetime | None:
    """解析 ISO 时间串（带/不带时区都支持）。"""
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _epoch_hour(value: datetime) -> int:
    return int(value.timestamp() // 3600)


def _activity_for(character_id: str, hour: int) -> str:
    """按 (character_id, 小时) 确定性选取活动。"""
    digest = hashlib.sha256(f"{character_id}:{hour}".encode("utf-8")).digest()
    index = int.from_bytes(digest[:4], "big") % len(ACTIVITIES)
    return ACTIVITIES[index]


class SimulationService:
    """虚拟时间服务。

    :param clock_repository: 时钟仓库；缺省内存实现。
    :param event_repository: 事件仓库；缺省内存实现。
    :param speed: 默认时间流速。
    :param real_time_provider: 真实时间来源（测试可注入假时钟）。
    """

    def __init__(
        self,
        clock_repository: SimClockRepository | None = None,
        event_repository: SimEventRepository | None = None,
        *,
        speed: float = DEFAULT_SPEED,
        real_time_provider=None,
    ) -> None:
        self._clocks: SimClockRepository = clock_repository or InMemorySimClockRepository()
        self._events: SimEventRepository = event_repository or InMemorySimEventRepository()
        self._speed = speed
        self._real_now = real_time_provider or _utc_now

    # ------------------------------------------------------------------
    # 时间
    # ------------------------------------------------------------------
    def now(self, character_id: str) -> str:
        """返回角色的虚拟当前时间（ISO 字符串），并按 ADR-05 离线推进。"""
        clock = self._load_clock(character_id)
        real_now = self._real_now()
        last_real = _parse(clock.last_real_time)
        virtual = _parse(clock.virtual_now)

        if last_real is None or virtual is None:
            # 首次访问：以真实时间为起点
            clock.virtual_now = _iso(real_now)
            clock.last_real_time = _iso(real_now)
            clock.last_event_hour = _epoch_hour(real_now) - 1
            self._clocks.save_clock(clock)
            return clock.virtual_now

        elapsed_real = (real_now - last_real).total_seconds()
        if elapsed_real < 0:  # 系统时间回拨：按 0 处理
            elapsed_real = 0.0
        virtual = virtual + timedelta(seconds=elapsed_real * clock.speed)
        clock.virtual_now = _iso(virtual)
        clock.last_real_time = _iso(real_now)
        self._clocks.save_clock(clock)

        # 离线期间产生的虚拟事件
        self.tick(character_id)
        return clock.virtual_now

    def advance(self, character_id: str, seconds: float) -> str:
        """手动推进虚拟时间（秒），返回新的虚拟时间。"""
        clock = self._load_clock(character_id)
        base = _parse(clock.virtual_now) or self._real_now()
        virtual = base + timedelta(seconds=float(seconds) * clock.speed)
        clock.virtual_now = _iso(virtual)
        clock.last_real_time = _iso(self._real_now())
        self._clocks.save_clock(clock)
        self.tick(character_id)
        return clock.virtual_now

    # ------------------------------------------------------------------
    # 事件
    # ------------------------------------------------------------------
    def tick(self, character_id: str) -> list[SimEvent]:
        """按虚拟时间生成生活事件（确定性，不依赖模型）。"""
        clock = self._load_clock(character_id)
        virtual = _parse(clock.virtual_now) or self._real_now()
        current_hour = _epoch_hour(virtual)
        last_hour = clock.last_event_hour
        if last_hour < 0:
            last_hour = current_hour - 1
        if current_hour <= last_hour:
            return []

        created: list[SimEvent] = []
        for hour in range(last_hour + 1, current_hour + 1):
            # 每推进 1 小时最多 1 条事件
            activity = _activity_for(character_id, hour)
            occurred = datetime.fromtimestamp(hour * 3600, tz=timezone.utc)
            event = SimEvent(
                id=new_event_id(),
                character_id=character_id,
                event_at=_iso(occurred),
                summary=_EVENT_TEMPLATE.format(activity=activity),
                kind="activity",
            )
            self._events.add_event(event)
            created.append(event)

        clock.last_event_hour = current_hour
        self._clocks.save_clock(clock)
        return created

    def list_events(self, character_id: str, limit: int = 50) -> list[SimEvent]:
        """列出角色的虚拟事件（按时间倒序）。"""
        return self._events.list_events(character_id, limit)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _load_clock(self, character_id: str) -> SimClock:
        clock = self._clocks.get_clock(character_id)
        if clock is None:
            clock = SimClock(
                character_id=character_id,
                virtual_now="",
                last_real_time="",
                speed=self._speed,
                last_event_hour=-1,
            )
        return clock


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------
def default_data_dir() -> Path:
    """默认数据目录：``%APPDATA%/NexusAI``（Windows）或 ``~/.nexus_ai``。"""
    env = os.environ.get("NEXUS_AI_DATA_DIR")
    if env:
        return Path(env)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "NexusAI"
    return Path.home() / ".nexus_ai"


def create_simulation_service(
    clock_repository: SimClockRepository | None = None,
    event_repository: SimEventRepository | None = None,
    *,
    speed: float = DEFAULT_SPEED,
    data_dir: str | Path | None = None,
    real_time_provider=None,
) -> SimulationService:
    """创建虚拟时间服务。

    未注入仓库时使用 JSON 文件后端（跨重启继续推进）；
    Agent 02 的 ``sim_clock`` / ``sim_events`` 表就绪后由调用方注入 SQLite 实现。
    """
    if clock_repository is None or event_repository is None:
        directory = Path(data_dir) if data_dir else default_data_dir()
        json_repo = JsonFileSimulationRepository(directory / "simulation.json")
        if clock_repository is None:
            clock_repository = json_repo
        if event_repository is None:
            event_repository = json_repo
    return SimulationService(
        clock_repository,
        event_repository,
        speed=speed,
        real_time_provider=real_time_provider,
    )
