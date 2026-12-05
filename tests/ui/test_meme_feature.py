"""表情包 UI：设置页人格开关、气泡动态挂图。"""
from __future__ import annotations

from nexus_ai.core.models import ChatMessage
from nexus_ai.services.memes import get_meme_library
from nexus_ai.ui.pages.settings_page import SettingsPage
from nexus_ai.ui.viewmodels.settings_vm import SettingsViewModel
from nexus_ai.ui.widgets.message_bubble import MessageBubble


def test_settings_page_lists_every_character(qtbot, services):
    page = SettingsPage(
        SettingsViewModel(services.settings), character_service=services.characters
    )
    qtbot.addWidget(page)
    expected = {character.id for character in services.characters.list_characters()}
    assert set(page._meme_character_switches) == expected


def test_character_meme_toggle_persists(qtbot, services):
    page = SettingsPage(
        SettingsViewModel(services.settings), character_service=services.characters
    )
    qtbot.addWidget(page)
    character_id = next(iter(page._meme_character_switches))
    page._meme_character_switches[character_id].setChecked(False)
    assert services.settings.get(f"meme.enabled.{character_id}") is False


def test_message_bubble_shows_meme_after_stream(qtbot):
    attachment = get_meme_library().descriptor("happy")
    message = ChatMessage(id="m1", role="assistant", content="看这个")
    bubble = MessageBubble(message, "白桃")
    qtbot.addWidget(bubble)
    bubble.set_attachments([attachment])
    assert len(bubble._images) == 1
    assert message.attachments[0]["category"] == "happy"
    assert bubble._text.isVisibleTo(bubble)
