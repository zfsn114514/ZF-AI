from dataclasses import replace

import pytest

from nexus_ai.ui.pages.chat_page import ChatPage

from nexus_ai.ui.dialogs.character_editor import CharacterEditorDialog
from nexus_ai.ui.viewmodels.interfaces import ChatMessage


@pytest.fixture
def isolated_group_store(monkeypatch, tmp_path):
    store = tmp_path / "group_chats.json"
    monkeypatch.setattr(ChatPage, "_resolve_group_store_path", staticmethod(lambda: store))
    return store


def test_group_stop_cancels_active_service_generation(isolated_group_store, window, tmp_path):
    page = window.chat_page
    page._group_store_path = tmp_path / "group_chats.json"
    character = window.character_vm.characters[0]
    group_id = "group-test"
    message = ChatMessage(id="stream-test", role="assistant", content="正在想", streaming=True, speaker_name=character.name)
    page._group_sessions[group_id] = {"id": group_id, "name": "测试群", "character_ids": [character.id], "messages": [message]}
    page._active_group_id = group_id
    page._group_busy = True
    page._group_generation_id = "generation-test"
    page._active_stream_msg_id = message.id
    page.chat_area.add_message(message)

    page.input_bar.stop_requested.emit()

    assert not page._group_busy
    assert not message.streaming
    assert message.error == "已取消"
    assert "generation-test" in page.chat_vm._service._cancelled


def test_group_store_round_trip_uses_application_data_file(isolated_group_store, window, tmp_path):
    page = window.chat_page
    page._group_store_path = tmp_path / "group_chats.json"
    character = window.character_vm.characters[0]
    message = ChatMessage(id="m1", role="assistant", content="群聊回复", speaker_name=character.name)
    page._group_sessions = {"g1": {"id": "g1", "name": "测试群", "character_ids": [character.id], "messages": [message]}}

    page._save_group_sessions()
    page._group_sessions.clear()
    page._load_group_sessions()

    restored = page._group_sessions["g1"]
    assert restored["name"] == "测试群"
    assert restored["messages"][0].speaker_name == character.name
    assert page._group_store_path.exists()


def test_existing_voice_design_description_keeps_explicit_model_marker(isolated_group_store, window):
    source = replace(window.character_vm.characters[0], voice_name="nexus:voicedesign:成熟、温暖的中低音女声")

    class VoiceService:
        @staticmethod
        def list_voices():
            return ["baotao", "baotao-clone"]

    dialog = CharacterEditorDialog(window.character_vm, character=source, voice_service=VoiceService())
    assert dialog._selected_voice() == "成熟、温暖的中低音女声"
    assert dialog._voice_setting_value() == source.voice_name
    dialog._voice_choice.setCurrentIndex(dialog._voice_choice.findData("baotao-clone"))
    assert dialog._voice_setting_value() == "baotao-clone"

    # A configured clone ID must not turn into a design prompt when the active
    # global engine cannot enumerate voices (for example, when it is SAPI).
    system_voice_service = type("SystemVoiceService", (), {"list_voices": lambda self: ["Microsoft Huihui Desktop"]})()
    clone_source = replace(source, voice_name="baotao-clone")
    clone_dialog = CharacterEditorDialog(window.character_vm, character=clone_source, voice_service=system_voice_service)
    assert clone_dialog._voice_setting_value() == "baotao-clone"
