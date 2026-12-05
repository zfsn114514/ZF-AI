"""Real controller and SQLite history; replace only model transport and audio I/O."""
from bootstrap import build_services, close_database_singletons, shutdown_services
from nexus_ai.services.chat.service import ChatRequestDefaults
from nexus_ai.ui.main_window import MainWindow
from tests.integration.test_end_to_end import _save_character
from tests.voice.test_realtime import FakeVoice


def test_text_voice_text_uses_one_role_and_confirmed_sqlite_history(qtbot, monkeypatch, services):
    real = build_services()
    requests = []
    answers = iter(["文字回答", "已播放。也完成了。播放中。未播放。", "继续回答"])
    def stream(request, options, *, on_chunk, **kwargs):
        requests.append(request.messages)
        answer = next(answers)
        on_chunk(answer)
        return answer

    monkeypatch.setattr("nexus_ai.services.chat.service.stream_chat", stream)
    try:
        role = _save_character(real, "连续性角色")
        real.chat.attach_defaults_resolver(lambda cid: ChatRequestDefaults(base_url="http://unused.invalid", model_id="offline"))
        services.chat = real.chat
        services.voice = voice = FakeVoice()
        voice.tts_available = lambda: (False, "离线测试")
        window = MainWindow(services)
        qtbot.addWidget(window)
        qtbot.waitUntil(lambda: bool(window.chat_vm.messages) or window.chat_vm.current_character is not None)
        with qtbot.waitSignal(window.chat_vm.history_loaded):
            window.chat_vm.set_character(role)
        assert window.chat_vm.send("文字问题")
        qtbot.waitUntil(lambda: not window.chat_vm.is_generating)
        window.switch_page(window.PAGE_VOICE)
        window._on_realtime_toggle()
        voice.final_cb("语音问题")
        qtbot.waitUntil(lambda: bool(voice.spoken))
        first_ack = voice._speak_done[-1]
        voice.finish_speech()
        first_ack()  # 重复确认不能推进队列或重复入库
        voice.finish_speech()
        late = voice._speak_done[-1]
        window._on_exit_voice_mode()
        late()
        assert window.chat_vm.send("继续文字")
        qtbot.waitUntil(lambda: not window.chat_vm.is_generating)
        def dialogue(messages):
            return [m["content"] for m in messages if m["role"] != "system"]
        assert all(role.name in msgs[0]["content"] for msgs in requests)
        assert dialogue(requests[1]) == ["文字问题", "文字回答", "语音问题"]
        expected = ["文字问题", "文字回答", "语音问题", "已播放。也完成了。", "继续文字"]
        assert dialogue(requests[2]) == expected
        assert [m.content for m in real.chat.get_history(role.id)] == expected + ["继续回答"]
    finally:
        shutdown_services(real)
        close_database_singletons()
