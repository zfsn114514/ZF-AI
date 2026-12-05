"""角色创建 / 编辑对话框。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QPushButton

from nexus_ai.ui.dialogs.character_editor import CharacterEditorDialog


def _wait_dialog_saved(qtbot, dialog, timeout=8000):
    qtbot.waitUntil(lambda: dialog.result() == 1, timeout=timeout)  # QDialog.Accepted


def test_new_character_validation_error(qtbot, window):
    dialog = CharacterEditorDialog(window.character_vm, character=None)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.mouseClick(dialog._save_btn, Qt.MouseButton.LeftButton)
    qtbot.wait(100)
    assert dialog.result() != 1  # 未被接受
    assert dialog._error_label.isVisible()
    assert "名称" in dialog._error_label.text()


def test_create_new_character(qtbot, window, services):
    dialog = CharacterEditorDialog(window.character_vm, character=None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog._name_edit.setText("夜雨")
    dialog._tags_edit.setText("冷静，诗人")
    dialog._persona_edit.setPlainText("夜里写作的观察者。")
    dialog._greeting_edit.setPlainText("夜里好。")
    qtbot.mouseClick(dialog._save_btn, Qt.MouseButton.LeftButton)
    _wait_dialog_saved(qtbot, dialog)
    saved = services.characters.get_character("夜雨") or next(
        (c for c in services.characters.list_characters() if c.name == "夜雨"), None
    )
    assert saved is not None
    assert saved.tags == ["冷静", "诗人"]
    # 侧边栏刷新后多一个角色
    qtbot.waitUntil(
        lambda: window.chat_page.sidebar._list.count() == 5, timeout=8000
    )
    qtbot.waitUntil(
        lambda: window.chat_page.sidebar.selected_character_id() == saved.id,
        timeout=3000,
    )


def test_character_rows_expose_edit_and_delete_actions(window):
    sidebar = window.chat_page.sidebar
    row = sidebar._list.itemWidget(sidebar._list.item(0))
    assert row.findChild(QPushButton, "characterRowAction") is not None
    assert row.findChild(QPushButton, "characterRowActionDanger") is not None


def test_delete_character_from_chat_sidebar(window, qtbot, monkeypatch):
    character = window.character_vm.characters[0]
    monkeypatch.setattr(
        QMessageBox, "question", lambda *_a, **_kw: QMessageBox.StandardButton.Yes
    )
    window.chat_page._confirm_delete_character(character)
    qtbot.waitUntil(
        lambda: window.character_vm.get_character(character.id) is None,
        timeout=5000,
    )
    assert window.chat_page.sidebar._list.count() == 3
    assert window.chat_vm.current_character is not None
    assert window.chat_vm.current_character.id != character.id


def test_edit_existing_character_prefills(qtbot, window, services):
    source = services.characters.get_character("char-lin")
    dialog = CharacterEditorDialog(window.character_vm, character=source)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.windowTitle() == "编辑角色"
    assert dialog._name_edit.text() == "林小柔"
    dialog._persona_edit.setPlainText("改过的人格设定。")
    qtbot.mouseClick(dialog._save_btn, Qt.MouseButton.LeftButton)
    _wait_dialog_saved(qtbot, dialog)
    updated = services.characters.get_character("char-lin")
    assert updated.persona == "改过的人格设定。"
