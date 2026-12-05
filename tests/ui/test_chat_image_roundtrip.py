"""Local-only composer → SQLite history → visible image regression."""
import os
from pathlib import Path

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QLabel

from nexus_ai.db import Database
from nexus_ai.runtime.adapters import SqliteChatRepositoryAdapter
from nexus_ai.services.chat.service import ChatServiceImpl


def test_image_only_send_renders_from_managed_copy_and_sqlite(window, qtbot, tmp_path, monkeypatch):
    page = window.chat_page
    vm = page.chat_vm
    home = tmp_path / "临时 profile #1"
    monkeypatch.setenv("NEXUS_AI_HOME", str(home))
    source = tmp_path / "图片 #1.png"
    image = QImage(80, 40, QImage.Format.Format_RGB32)
    color = QColor("#6844bb")
    image.fill(color)
    assert image.save(str(source))

    def user_bubble():
        return next(b for b in page.chat_area._bubbles.values() if b.message.attachments)

    def assert_preview(bubble):
        preview = bubble.bubble.findChild(QLabel, "bubbleImage")
        assert preview is not None
        qtbot.waitUntil(preview.isVisible)
        pixmap = preview.pixmap()
        assert not pixmap.isNull() and pixmap.size() == image.size()
        assert pixmap.toImage().pixelColor(20, 10) == color

    db = Database(tmp_path / "chat.sqlite")
    db.characters.save(vm.current_character)
    service = ChatServiceImpl(SqliteChatRepositoryAdapter(db.messages, db.connections))
    monkeypatch.setattr(vm, "_service", service)  # No provider configured: no network.
    try:
        page.input_bar.files_picked.emit([str(source)])
        attachment, = page.input_bar._attachments
        managed = Path(attachment["path"])
        assert managed.is_relative_to(home) and managed.read_bytes() == source.read_bytes()
        if os.name == "nt":
            assert managed.drive and "\\" in attachment["path"]
        source.unlink()
        page.input_bar._send_btn.click()
        immediate = user_bubble()
        assert immediate.message.attachments == [attachment]
        assert_preview(immediate)
        qtbot.waitUntil(lambda: not vm.is_generating)
        vm.reload_confirmed_history()
        restored = user_bubble()
        assert restored is not immediate and restored.message.attachments == [attachment]
        assert_preview(restored)
        managed.unlink()
        vm.reload_confirmed_history()
        missing = user_bubble().bubble.findChild(QLabel, "bubbleImage")
        qtbot.waitUntil(missing.isVisible)
        assert missing.pixmap().isNull()
        assert "图片不可用" in missing.text() and source.name in missing.text()
    finally:
        service.shutdown()
        db.close()
