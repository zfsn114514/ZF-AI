"""关系图谱 ViewModel：以某个角色为中心的关系列表。

线程契约
--------
``RelationshipService`` 的方法都是**同步本地调用**（SQLite 查询，毫秒级），
因此直接�� GUI 线程调用，不占用线程池。

错误处理
--------
服务抛出的任何异常都转成 ``operation_failed`` 信号，由页面显示横幅，
**绝不从 Qt 回调里向上抛**（会打断事件循环导致白屏）。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    CharacterService,
    Relationship,
    RelationshipService,
    USER_ID,
)

#: 关系阶段 -> 中文名（页面用）
STAGE_LABELS: dict[str, str] = {
    "stranger": "陌生",
    "acquaintance": "相识",
    "friend": "朋友",
    "close": "亲近",
    "intimate": "亲密",
}

#: 关系阶段 -> 徽标 objectName（不同颜色区分）
STAGE_BADGES: dict[str, str] = {
    "stranger": "relBadgeStranger",
    "acquaintance": "relBadgeAcquaintance",
    "friend": "relBadgeFriend",
    "close": "relBadgeClose",
    "intimate": "relBadgeIntimate",
}


class RelationshipViewModel(QObject):
    """关系页的全部状态与操作。"""

    relationships_changed = Signal(list)   # list[Relationship]
    characters_changed = Signal(list)      # list[Character]
    operation_failed = Signal(str)         # 错误横幅文案
    operation_ok = Signal(str)             # 轻提示文案

    def __init__(
        self,
        relationship_service: RelationshipService,
        character_service: CharacterService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._relationships = relationship_service
        self._characters = character_service
        self.current_character: Character | None = None
        self.characters: list[Character] = []
        self.relationships: list[Relationship] = []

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
    # 读取
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        character = self.current_character
        if character is None:
            self.relationships = []
            self.relationships_changed.emit([])
            return
        try:
            self.relationships = list(self._relationships.list_for(character.id))
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取关系失败：{exc}")
            return
        self.relationships_changed.emit(self.relationships)

    # ------------------------------------------------------------------
    # 展示辅助（供页面渲染，不涉及业务）
    # ------------------------------------------------------------------
    def counterpart_id(self, relationship: Relationship) -> str:
        """返回这条关系的「对方」id（关系有方向）。"""
        if self.current_character is None:
            return relationship.to_character_id
        if relationship.from_character_id == self.current_character.id:
            return relationship.to_character_id
        return relationship.from_character_id

    def counterpart_name(self, relationship: Relationship) -> str:
        """对方显示名；``__user__`` 显示为「你」。"""
        other_id = self.counterpart_id(relationship)
        if other_id == USER_ID:
            return "你"
        other = next((c for c in self.characters if c.id == other_id), None)
        return other.name if other is not None else "未知角色"

    def counterpart_color(self, relationship: Relationship) -> str:
        other_id = self.counterpart_id(relationship)
        other = next((c for c in self.characters if c.id == other_id), None)
        return other.avatar_color if other is not None else ""

    def stage_label(self, relationship: Relationship) -> str:
        return STAGE_LABELS.get(relationship.stage, relationship.stage)
