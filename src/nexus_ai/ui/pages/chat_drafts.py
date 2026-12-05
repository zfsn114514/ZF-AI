"""Plain-text composer drafts in a dedicated, profile-local INI file."""
from PySide6.QtCore import QSettings

from nexus_ai.core.config import resolve_data_dir


def draft_settings() -> QSettings:
    return QSettings(str(resolve_data_dir() / 'chat-drafts.ini'), QSettings.Format.IniFormat)


def draft_key(kind: str, identifier: str) -> str:
    # IDs are opaque: slashes and case must not collide in INI keys.
    return f'{kind}/{identifier.encode("utf-8").hex()}'