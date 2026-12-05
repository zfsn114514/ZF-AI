"""聊天页：角色列表、切换、发送输入、清空、语音回填。"""
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton
from nexus_ai.ui.pages.chat_page import ChatPage


def test_character_list_shown(window):
    sidebar = window.chat_page.sidebar
    assert sidebar._list.count() == 4
    assert sidebar._list.isVisible()
    assert not sidebar._state.isVisible()  # loading 态已隐藏


def test_select_character_updates_ui_and_history(window, qtbot):
    page = window.chat_page
    sidebar = page.sidebar
    sidebar.select_character("char-alpha")
    qtbot.waitUntil(lambda: page._page_title.text() == "阿尔法", timeout=5000)
    assert page.info_panel._name.text() == "阿尔法"
    # 历史里是阿尔法的开场白
    qtbot.waitUntil(
        lambda: any(
            "系统在线" in b.message.content
            for b in page.chat_area._bubbles.values()
        ),
        timeout=5000,
    )
    texts = [b.message.content for b in page.chat_area._bubbles.values()]
    assert any("系统在线" in t for t in texts)


def test_send_message_via_button(window, qtbot):
    page = window.chat_page
    before = page.chat_area.bubble_count()
    page.input_bar._input.setPlainText("你好")
    qtbot.mouseClick(page.input_bar._send_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: page.chat_area.bubble_count() >= before + 2, timeout=5000
    )
    assert page.input_bar._input.toPlainText() == ""  # 发送后输入框清空
    # 用户消息气泡内容正确
    user_texts = [
        b.message.content for b in page.chat_area._bubbles.values()
        if b.message.role == "user"
    ]
    assert "你好" in user_texts


def test_send_disabled_when_input_empty(window):
    page = window.chat_page
    page.input_bar._input.setPlainText("   ")
    assert not page.input_bar._send_btn.isEnabled()
    page.input_bar._input.setPlainText("内容")
    assert page.input_bar._send_btn.isEnabled()


def test_enter_sends_and_shift_enter_newline(window, qtbot):
    page = window.chat_page
    before = page.chat_area.bubble_count()
    inp = page.input_bar._input
    inp.setPlainText("第一行")
    # 注意：QTest.keyClicks 输入 CJK 会在 offscreen 平台挂起，
    # 因此用 setPlainText 设置文本，仅用 keyClick 测试按键行为。
    QTest.keyClick(inp, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert "\n" in inp.toPlainText()  # Shift+Enter 换行，不发送
    assert page.chat_area.bubble_count() == before
    QTest.keyClick(inp, Qt.Key.Key_Return)  # Enter 发送
    qtbot.waitUntil(
        lambda: page.chat_area.bubble_count() >= before + 2, timeout=5000
    )
    assert inp.toPlainText() == ""  # 发送后清空


def test_clear_history_shows_empty_state(window, qtbot):
    """清空对话的**能力**保留（右上角入口已移除，改由 ViewModel 调用）。"""
    page = window.chat_page
    assert page.chat_area.bubble_count() >= 1
    page.chat_vm.clear_history()
    qtbot.waitUntil(lambda: page.chat_area.bubble_count() == 0, timeout=3000)
    assert page.chat_area._empty_label.isVisible()


def test_clear_chat_button_removed_from_header(window):
    """右上角不再有"清空对话"入口（能力仍在 ViewModel 里）。"""
    page = window.chat_page
    assert not hasattr(page, "_clear_btn")
    labels = [
        button.text()
        for button in page.findChildren(QPushButton)
        if button.isVisible()
    ]
    assert not any("清空" in text for text in labels)


def test_voice_input_fills_input_box(window, qtbot):
    page = window.chat_page
    mic = page.input_bar._voice._mic_btn
    mic.setChecked(True)
    qtbot.waitUntil(
        lambda: "今天天气不错" in page.input_bar._input.toPlainText(),
        timeout=5000,
    )
    assert not mic.isChecked()  # 识别结束后自动复位


def test_voice_panel_probe_is_async_not_blocking(qtbot):
    """可用性探测在后台线程执行，不阻塞聊天页构造；回写后麦克风按钮启用。"""
    import threading

    from nexus_ai.ui.widgets.voice_panel import VoicePanel

    class ProbeCountingVoice:
        def __init__(self) -> None:
            self.probe_calls = 0
            self.probe_thread_id: int | None = None

        def availability(self):
            self.probe_calls += 1
            self.probe_thread_id = threading.get_ident()
            return (True, "")

        def start_listening(self, *_a, **_k):
            return "sid"

        def stop_listening(self) -> None:
            pass

        def stop_speaking(self) -> None:
            pass

    voice = ProbeCountingVoice()
    panel = VoicePanel(voice)
    qtbot.addWidget(panel)
    # 探测在后台线程，而非构造所在的 GUI 线程。
    qtbot.waitUntil(lambda: voice.probe_calls == 1, timeout=3000)
    assert voice.probe_thread_id != threading.get_ident()
    qtbot.waitUntil(lambda: panel._mic_btn.isEnabled(), timeout=3000)

