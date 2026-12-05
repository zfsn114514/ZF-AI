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


def test_inspect_and_correct_from_page(store, monkeypatch):

    from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit, QPushButton
    from nexus_ai.ui.pages.memory_page import MemoryPage, _MemoryEditorDialog
    from nexus_ai.ui.viewmodels.memory_vm import MemoryViewModel

    db, service = store
    app = QApplication.instance() or QApplication([])
    vm = MemoryViewModel(service, SimpleNamespace(list_characters=lambda: [Character(id="c", name="角色")]))
    page = MemoryPage(vm)
    page.show()
    db.messages.append("c", ChatMessage("actual", "user", ORIGINAL))
    assert vm.accept_candidates(service.extract_candidates("c")[:1]) == 1
    source = page.findChild(QPushButton, "memorySource")
    assert source is not None
    source.click()
    app.processEvents()
    dialog = page.findChild(QDialog, "sourceDialog")
    assert dialog.findChild(QPlainTextEdit).toPlainText() == ORIGINAL
    assert "用户" in dialog.windowTitle()
    dialog.close()
    def edit(dlg):
        dlg._content.setPlainText("更正后的记忆")
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(_MemoryEditorDialog, "exec", edit)
    next(b for b in page.findChildren(QPushButton) if b.toolTip() == "编辑").click()
    assert vm.memories[0].content == "更正后的记忆"
    assert service.source_utterance(vm.memories[0]) == ("user", ORIGINAL)
    page.close()


def test_absent_sources_never_reconstruct_evidence(store):
    from dataclasses import replace
    from nexus_ai.ui.viewmodels.memory_vm import MemoryViewModel

    db, service = store
    vm = MemoryViewModel(service, None)
    db.messages.append("c", ChatMessage("actual", "user", ORIGINAL))
    extracted = service.remember_many("c", service.extract_candidates("c"))[0]
    manual = service.add_memory("c", ORIGINAL)
    legacy = db.memories.add(replace(extracted, id="old", source_message_id=None, source_offset=None))
    assert vm.source_detail(manual)[0] == "无关联原话"
    assert vm.source_detail(legacy)[0] == "无来源记录"
    db.messages.delete_for_character("c")
    db.characters.save(Character(id="other", name="其他角色"))
    db.messages.append("other", ChatMessage("actual", "user", ORIGINAL))
    assert vm.source_detail(extracted)[0] == "原话不可用"
    for row in (manual, legacy, extracted):
        assert ORIGINAL not in vm.source_detail(row)[1]
