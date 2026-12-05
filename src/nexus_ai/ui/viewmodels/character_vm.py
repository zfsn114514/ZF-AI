"""角色管理 ViewModel。"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QObject, Signal

from nexus_ai.ui.async_runner import AsyncRunner
from nexus_ai.ui.viewmodels.interfaces import Character, CharacterService


class CharacterViewModel(QObject):
    characters_loaded = Signal(list)      # list[Character]
    character_saved = Signal(object)      # Character
    character_deleted = Signal(str)
    load_failed = Signal(str)
    save_failed = Signal(str)

    def __init__(self, service: CharacterService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._runner = AsyncRunner(self)
        self.characters: list[Character] = []

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        """异步加载角色列表；加载期间 UI 可展示 loading 态。"""

        def _load() -> Any:
            return self._service.list_characters()

        self._runner.run(
            _load,
            on_success=self._on_loaded,
            on_error=self.load_failed.emit,
        )

    def _on_loaded(self, characters: Any) -> None:
        self.characters = list(characters)
        self.characters_loaded.emit(self.characters)

    # ------------------------------------------------------------------
    def save_character(self, character: Character) -> None:
        def _save() -> Character:
            return self._service.save_character(character)

        self._runner.run(
            _save,
            on_success=self._on_saved,
            on_error=self.save_failed.emit,
        )

    def _on_saved(self, character: Any) -> None:
        self.character_saved.emit(character)
        # 保存成功后刷新列表
        self.refresh()

    def delete_character(self, character_id: str) -> None:
        def _deleted(_result) -> None:
            self.character_deleted.emit(character_id)
            self.refresh()

        self._runner.run(
            lambda: self._service.delete_character(character_id),
            on_success=_deleted,
            on_error=self.load_failed.emit,
        )

    def get_character(self, character_id: str) -> Character | None:
        for c in self.characters:
            if c.id == character_id:
                return c
        return None
