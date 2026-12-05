"""角色日记 ViewModel：日记列表、选中、手动补记与删除。

线程契约：``JournalService`` 全部是同步本地调用，直接在 GUI 线程执行。
异常一律转 ``operation_failed`` 信号。
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    CharacterService,
    JournalEntry,
    JournalService,
)

#: 心情 -> (中文名, 徽标 objectName)
MOOD_LABELS: dict[str, tuple[str, str]] = {
    "happy": ("愉快", "moodHappy"),
    "calm": ("平静", "moodCalm"),
    "low": ("低落", "moodLow"),
}


class JournalViewModel(QObject):
    """日记页的全部状态与操作。"""

    entries_changed = Signal(list)      # list[JournalEntry]
    characters_changed = Signal(list)    # list[Character]
    entry_selected = Signal(object)      # JournalEntry | None
    operation_failed = Signal(str)
    operation_ok = Signal(str)

    def __init__(
        self,
        journal_service: JournalService,
        character_service: CharacterService,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._journal = journal_service
        self._characters = character_service
        self.current_character: Character | None = None
        self.characters: list[Character] = []
        self.entries: list[JournalEntry] = []
        self.current_entry: JournalEntry | None = None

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
            self.entries = []
            self.current_entry = None
            self.entries_changed.emit([])
            self.entry_selected.emit(None)
            return
        try:
            self.entries = list(self._journal.list_entries(character.id))
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"读取日记失败：{exc}")
            return
        self.entries_changed.emit(self.entries)
        # 默认选中第一条（列表已按日期倒序）
        if self.entries:
            self.select_entry(self.entries[0].id)
        else:
            self.current_entry = None
            self.entry_selected.emit(None)

    def select_entry(self, entry_id: str) -> None:
        entry = next((e for e in self.entries if e.id == entry_id), None)
        if entry is None:
            return
        self.current_entry = entry
        self.entry_selected.emit(entry)

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def add_manual(self, content: str) -> bool:
        character = self.current_character
        if character is None:
            self.operation_failed.emit("请先选择一个角色")
            return False
        text = (content or "").strip()
        if not text:
            self.operation_failed.emit("日记内容不能为空")
            return False
        try:
            entry = self._journal.add_manual(character.id, text)
        except (ValueError, KeyError) as exc:
            self.operation_failed.emit(str(exc))
            return False
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"补记失败：{exc}")
            return False
        self.refresh()
        if entry is not None:
            self.select_entry(entry.id)
        self.operation_ok.emit("已补记")
        return True

    def delete_entry(self, entry_id: str) -> bool:
        try:
            self._journal.delete_entry(entry_id)
        except KeyError:
            self.operation_failed.emit("这条日记已经不存在了")
            return False
        except Exception as exc:  # noqa: BLE001
            self.operation_failed.emit(f"删除失败：{exc}")
            return False
        self.refresh()
        self.operation_ok.emit("已删除")
        return True

    # ------------------------------------------------------------------
    # 展示辅助
    # ------------------------------------------------------------------
    def mood_label(self, entry: JournalEntry) -> str:
        return MOOD_LABELS.get(entry.mood, ("平静", "moodCalm"))[0]
