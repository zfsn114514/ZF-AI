from types import SimpleNamespace

import pytest

from nexus_ai.core.models import Character, ChatMessage
from nexus_ai.db import Database
from nexus_ai.services.memory import MemoryServiceImpl


@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / "memory.db")
    db.characters.save(Character(id="c", name="角色"))
    service = MemoryServiceImpl(db.memories, db.messages.list_by_character)
    yield db, service
    db.close()


ORIGINAL = "我喜欢喝冰美式咖啡。\n<b>你好</b>！"


def test_extraction_and_correction_keep_exact_evidence(store):
    db, service = store
    db.messages.append("c", ChatMessage("decoy", "assistant", ORIGINAL))
    db.messages.append("c", ChatMessage("actual", "user", ORIGINAL))
    candidates = service.extract_candidates("c")
    saved = service.remember_many("c", candidates)[0]
    service.update_memory(saved.id, "现在只喝红茶")
    corrected = db.memories.get(saved.id)
    assert corrected.source == "extracted"
    assert corrected.source_message_id == "actual"
    assert service.source_utterance(corrected) == ("user", ORIGINAL)
    assert not any(c.content == saved.content for c in service.extract_candidates("c"))

