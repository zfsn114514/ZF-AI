"""生活时间线 ViewModel：虚拟当前时间 + 事件流。

线程契约
--------
``SimulationService`` 的方法都是同步本地调用（SQLite 查询），直接调用；
UI 侧的**每秒刷新显示**由页面用 QTimer 驱动，**不查库**——
虚拟时间的权威推进由业务侧 ``SimulationService.tick()`` 负责
（每分钟一次），页面只做展示。

流速来自设置项 ``simulation.speed``（默认 1.0）。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    CharacterService,
    SettingsService,
    SimEvent,
    SimulationService,
)

DEFAULT_SPEED = 1.0


class TimelineViewModel(QObject):
    """时间线页的全部状态与操作。"""

    events_changed = Signal(list)        # list[SimEvent]
    virtual_now_changed = Signal(str)    # ISO 时间串
    characters_changed = Signal(list)    # list[Character]
    speed_changed = Signal(float)
    operation_failed = Signal(str)
    operation_ok = Signal(str)

    def __init__(
        self,
        simulation_service: SimulationService,
        character_service: CharacterService,
        settings_service: SettingsService | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._simulation = simulation_service
        self._characters = character_service
        self._settings = settings_service
        self.current_character: Character | None = None
        self.characters: list[Character] = []
        self.events: list[SimEvent] = []
        self.virtual_now: str = ""
        self._speed: float = DEFAULT_SPEED

    # ------------------------------------------------------------------
    # 角色
    # ------------------------------------------------------------------
    def load_characters(self, preferred_id: str | None = None) -> list[Character]:
        try:
            characters = list(self._characters.list_characters())
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取角色列表失败：{exc}")
            characters = []

        self.characters = characters
        # **先定好 current_character 再广播**：页面渲染下拉框时读的是
        # `current_character`，先 emit 会让页面用旧选中项渲染，
        # 于是刷新后选中的人和下拉框显示的人对不上。
        target = None
        if preferred_id:
            target = next((c for c in characters if c.id == preferred_id), None)
        if target is None and characters:
            target = characters[0]
        self.current_character = target
        self.characters_changed.emit(characters)
        self.refresh()
        return characters

    def select_character_by_id(self, character_id: str) -> None:
        character = next((c for c in self.characters if c.id == character_id), None)
        if character is None:
            self.load_characters(character_id)
            return
        self.set_character(character)

    def set_character(self, character: Character) -> None:
        if self.current_character is not None and character.id == self.current_character.id:
            return
        self.current_character = character
        self.refresh()

    # ------------------------------------------------------------------
    # 流速
    # ------------------------------------------------------------------
    @property
    def speed(self) -> float:
        return self._speed

    def refresh_speed(self) -> float:
        """从设置项读取流速（``simulation.speed``）。"""
        value = DEFAULT_SPEED
        if self._settings is not None:
            try:
                raw = self._settings.get("simulation.speed", DEFAULT_SPEED)
                value = float(raw)
            except Exception:  # noqa: BLE001
                value = DEFAULT_SPEED
        if value <= 0:
            value = DEFAULT_SPEED
        changed = value != self._speed
        self._speed = value
        if changed:
            self.speed_changed.emit(value)
        return value

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        character = self.current_character
        if character is None:
            self.events = []
            self.events_changed.emit([])
            self.virtual_now = ""
            self.virtual_now_changed.emit("")
            return
        self.refresh_speed()
        try:
            self.virtual_now = str(self._simulation.now(character.id))
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取虚拟时间失败：{exc}")
        else:
            self.virtual_now_changed.emit(self.virtual_now)

        try:
            self.events = list(self._simulation.list_events(character.id))
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取生活事件失败：{exc}")
            return
        self.events_changed.emit(self.events)

    def tick(self) -> list[SimEvent]:
        """推进虚拟时钟并拉取新事件（由页面的分钟级定时器调用）。"""
        character = self.current_character
        if character is None:
            return []
        try:
            new_events = list(self._simulation.tick(character.id))
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"推进虚拟时间失败：{exc}")
            return []
        if new_events:
            self.refresh()
        return new_events

    # ------------------------------------------------------------------
    # 展示辅助
    # ------------------------------------------------------------------
    @staticmethod
    def format_virtual_time(iso_text: str) -> str:
        """把 ISO 时间串格式化成「2026-11-20 09:00」这类可读形式。"""
        if not iso_text:
            return "--:--"
        text = iso_text.replace("T", " ")
        if "." in text:
            text = text.split(".", 1)[0]
        if "+" in text:
            text = text.split("+", 1)[0]
        return text[:16]

    @staticmethod
    def format_event_time(iso_text: str) -> str:
        """事件时间只取「MM-DD HH:MM」。"""
        if not iso_text:
            return ""
        text = iso_text.replace("T", " ")
        if "+" in text:
            text = text.split("+", 1)[0]
        return text[5:16]
