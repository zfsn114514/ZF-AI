"""角色日记服务（Agent 04，V2）。

对外入口::

    from nexus_ai.services.journal import create_journal_service

    journal = create_journal_service()
    entry = journal.append_turn("char-lin", "你吃了吗？", "吃了。", "2026-11-21T10:00:00")
"""
from .models import MOOD_CALM, MOOD_CHEERFUL, MOOD_LOW, JournalEntry
from .repository import (
    InMemoryJournalRepository,
    JournalRepository,
    JsonFileJournalRepository,
    new_entry_id,
)
from .sentiment import estimate_sentiment, mood_from_sentiment
from .service import (
    MAX_CONTENT_CHARS,
    JournalService,
    create_journal_service,
    default_data_dir,
)

__all__ = [
    "JournalService",
    "JournalEntry",
    "JournalRepository",
    "InMemoryJournalRepository",
    "JsonFileJournalRepository",
    "create_journal_service",
    "default_data_dir",
    "estimate_sentiment",
    "mood_from_sentiment",
    "new_entry_id",
    "MAX_CONTENT_CHARS",
    "MOOD_CHEERFUL",
    "MOOD_LOW",
    "MOOD_CALM",
]
