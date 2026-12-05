"""角色日记的数据模型。

日记是**角色视角**的第一人称记录，不是对话记录的副本。

``JournalEntry`` 由 ``nexus_ai.core.models`` 统一提供（共享数据类），
本模块只保留心情常量。
"""
from __future__ import annotations

from nexus_ai.core.models import JournalEntry

__all__ = ["JournalEntry", "MOOD_CHEERFUL", "MOOD_LOW", "MOOD_CALM", "MOODS"]

MOOD_CHEERFUL = "愉快"
MOOD_LOW = "低落"
MOOD_CALM = "平静"

MOODS: tuple[str, ...] = (MOOD_CHEERFUL, MOOD_LOW, MOOD_CALM)
