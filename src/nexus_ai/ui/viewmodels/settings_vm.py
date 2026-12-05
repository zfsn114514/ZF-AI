"""设置 ViewModel。"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from nexus_ai.ui.viewmodels.interfaces import SettingsService


class SettingsViewModel(QObject):
    value_changed = Signal(str, object)

    def __init__(self, service: SettingsService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._service = service

    def get(self, key: str, default=None):
        return self._service.get(key, default)

    def set(self, key: str, value) -> None:
        # SettingsService.set is a small cache update; disk I/O is debounced by
        # the service itself. Running each change in a thread pool allowed rapid
        # slider/spin-box edits to execute out of order, so an older value could
        # overwrite the final selection (and be what the next launch loaded).
        self._service.set(key, value)
        self.value_changed.emit(key, value)
