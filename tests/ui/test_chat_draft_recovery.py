"""Drafts are local composer state, never messages."""
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtTest import QSignalSpy

from nexus_ai.ui.pages.chat_page import ChatPage
from nexus_ai.ui.viewmodels.character_vm import CharacterViewModel
from nexus_ai.ui.viewmodels.chat_vm import ChatViewModel
from nexus_ai.ui.viewmodels.provider_vm import ProviderViewModel


@pytest.fixture
def open_page(qtbot, services, monkeypatch, tmp_path):
    # Existing group-session preferences must not touch the platform registry.
    monkeypatch.setattr('nexus_ai.ui.pages.chat_page.QSettings', lambda: QSettings(
        str(tmp_path / 'groups.ini'), QSettings.Format.IniFormat))

    def create():
        page = ChatPage(ChatViewModel(services.chat), CharacterViewModel(services.characters),
                        ProviderViewModel(services.providers), None)
        qtbot.addWidget(page)
        qtbot.waitUntil(lambda: page.chat_vm.current_character is not None)
        return page
    return create


def test_switch_and_reopen_restore_only_the_selected_text(open_page):
    page = open_page()
    first, second = [c.id for c in page.character_vm.characters[:2]]
    spy = QSignalSpy(page.input_bar.send_requested)
    page.sidebar.select_character(first)
    text = '  未发送\n<原文> 🙂  '
    page.input_bar._input.setPlainText(text)
    page.input_bar.set_attachments([{'name': '私密.txt'}])
    page.sidebar.select_character(second)
    assert page.input_bar._input.toPlainText() == ''
    assert not page.input_bar._attachments
    page.input_bar._input.setPlainText('第二份')
    page.sidebar.select_character(first)
    assert page.input_bar._input.toPlainText() == text
    assert not page.input_bar._attachments
    assert spy.count() == 0
    page.close()
    restarted = open_page()
    assert restarted.input_bar._input.toPlainText() == text
    restarted.sidebar.select_character(second)
    assert restarted.input_bar._input.toPlainText() == '第二份'
