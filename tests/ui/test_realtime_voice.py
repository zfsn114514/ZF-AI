from __future__ import annotations

from nexus_ai.services.voice.realtime import RealtimeState
from nexus_ai.ui.pages.voice_page import VoicePage
from nexus_ai.ui.viewmodels.realtime_vm import RealtimeVoiceViewModel
from tests.voice.test_realtime import FakeChat, FakeVoice


def test_voice_page_updates_one_plain_text_reply(qtbot):
    page = VoicePage()
    qtbot.addWidget(page)
    page.set_character("char-1", "角色")
    page.append_user_text("用户 <b>文本</b>")
    page.append_reply_text("先")
    page.append_reply_text("先后 <i>文本</i>")

    plain = page._transcript.toPlainText()
    assert plain.count("角色：") == 1
    assert plain.count("先后 <i>文本</i>") == 1
    assert "用户 <b>文本</b>" in plain
    assert "角色：先后 <i>文本</i>" in plain


def test_realtime_viewmodel_preserves_history_on_stop_and_restart(qtbot):
    voice = FakeVoice()
    chat = FakeChat()
    vm = RealtimeVoiceViewModel(voice, chat)
    vm.set_character("char-1", "角色")

    assert vm.start() is True
    voice.final_cb("第一轮问题")
    chat.emit("第一轮回答。")
    chat.finish("第一轮回答。")
    voice.finish_speech()
    vm.stop()

    assert len(vm.history()) == 2
    assert vm.start() is True
    voice.final_cb("第二轮问题")
    assert chat.sent == ["第一轮问题", "第二轮问题"]
    vm.stop()


def test_realtime_viewmodel_clears_history_when_character_changes(qtbot):
    voice = FakeVoice()
    chat = FakeChat()
    vm = RealtimeVoiceViewModel(voice, chat)
    vm.set_character("char-1", "角色一")
    assert vm.start() is True
    voice.final_cb("第一轮问题")
    chat.finish("第一轮回答")
    vm.stop()

    vm.set_character("char-2", "角色二")
    assert vm.history() == []
    assert vm.start() is True
    voice.final_cb("第二个角色的问题")
    assert chat.sent == ["第一轮问题", "第二个角色的问题"]
    vm.stop()


def test_role_change_revokes_previous_voice_callbacks(qtbot, services):
    from nexus_ai.ui.main_window import MainWindow
    services.voice = voice = FakeVoice()
    window = MainWindow(services)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: window.chat_vm.current_character is not None)
    first = window.chat_vm.current_character
    other = next(role for role in window.character_vm.characters if role.id != first.id)
    window.switch_page(window.PAGE_VOICE)
    window._on_realtime_toggle()
    old_final = voice.final_cb
    with qtbot.waitSignal(window.chat_vm.history_loaded):
        window.chat_vm.set_character(other)
    old_final("不属于新角色")
    assert not window.realtime_vm.is_running
    assert all(m.content != "不属于新角色" for role in (first, other)
               for m in services.chat.get_history(role.id))


def test_realtime_viewmodel_error_state_stops_running_session(qtbot):
    voice = FakeVoice()
    chat = FakeChat()
    vm = RealtimeVoiceViewModel(voice, chat)
    vm.set_character("char-1", "角色")
    assert vm.start() is True

    voice.error_cb("麦克风断开")

    assert vm.is_running is False
    assert vm._session.state == RealtimeState.ERROR
