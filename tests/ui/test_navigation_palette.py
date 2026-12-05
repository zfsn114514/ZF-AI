from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit, QListWidget, QPushButton


def test_shortcut_search_and_open(window, qtbot):
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    qtbot.keyClick(window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    dialog = window.findChild(QDialog, "navigationPalette")
    assert dialog is not None and dialog.isVisible()
    search = dialog.findChild(QLineEdit)
    search.setText("  DiArY  ")
    assert dialog.findChild(QListWidget).count() == 1
    qtbot.keyClick(search, Qt.Key.Key_Return)
    assert not dialog.isVisible()
    assert window.stack.currentWidget() is window.journal_page
    assert window._journal_nav.isChecked()


def test_filter_keyboard_empty_state_and_cancel(window, qtbot):
    dialog = window._palette
    dialog.present()
    search = dialog.findChild(QLineEdit)
    results = dialog.findChild(QListWidget)
    assert results.count() == window.stack.count()
    qtbot.keyClick(search, Qt.Key.Key_Down)
    assert results.currentItem().text() == "记忆"
    qtbot.keyClick(search, Qt.Key.Key_Up)
    assert results.currentItem().text() == "对话"
    search.setText("人设")
    assert results.currentItem().text() == "人格工作室"
    search.setText("不存在的页面")
    assert results.count() == 0
    assert any("未找到" in label.text() and label.isVisible() for label in dialog.findChildren(QLabel))
    qtbot.keyClick(search, Qt.Key.Key_Return)
    assert dialog.isVisible()
    qtbot.keyClick(search, Qt.Key.Key_Escape)
    assert not dialog.isVisible() and window._chat_nav.isChecked()


def test_launcher_available_in_both_nav_modes(window, qtbot):
    launcher = next((b for b in window._navigation.findChildren(QPushButton) if "Ctrl+K" in b.text()), None)
    assert launcher is not None
    for collapsed in (False, True):
        if collapsed:
            window._collapse_nav.click()
            assert launcher.accessibleName() and not launcher.icon().isNull()
            assert "Ctrl+K" in launcher.toolTip()
        qtbot.mouseClick(launcher, Qt.MouseButton.LeftButton)
        assert window._palette.isVisible()
        window._palette.reject()


def test_voice_palette_exit_stops_session_and_syncs_nav(window, qtbot, monkeypatch):
    from unittest.mock import Mock

    dialog = window._palette
    dialog.present()
    dialog.search.setText("通话")
    qtbot.keyClick(dialog.search, Qt.Key.Key_Return)
    assert window._voice_nav.isChecked() and not window.realtime_vm.is_running
    session = Mock(is_running=True)
    session.history.return_value = []
    monkeypatch.setattr(window.realtime_vm, "_session", session)
    dialog.present()
    dialog.reject()
    session.stop.assert_not_called()
    dialog.present()
    dialog.search.setText("preferences")
    qtbot.keyClick(dialog.search, Qt.Key.Key_Return)
    session.stop.assert_called_once()
    assert not window.realtime_vm.is_running
    assert window.stack.currentWidget() is window.settings_page and window._settings_nav.isChecked()
    window._voice_nav.click()
    window.voice_page.exit_requested.emit()
    assert window.stack.currentWidget() is window.chat_page and window._chat_nav.isChecked()
