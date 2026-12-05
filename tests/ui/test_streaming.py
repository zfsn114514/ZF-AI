"""流式输出与生成取消。"""
from nexus_ai.ui.widgets.chat_area import ChatArea


def _wait_idle(qtbot, page, timeout=15000):
    qtbot.waitUntil(lambda: not page.chat_vm.is_generating, timeout=timeout)


def test_streaming_completes_with_expected_text(window, qtbot):
    page = window.chat_page
    before = page.chat_area.bubble_count()
    page.chat_vm.send("你好")
    qtbot.waitUntil(lambda: page.chat_vm.is_generating, timeout=3000)
    assert page.chat_area.bubble_count() == before + 2  # 用户消息 + 流式占位
    qtbot.waitUntil(lambda: not page.chat_vm.is_generating, timeout=15000)
    bubble = [
        b for b in page.chat_area._bubbles.values()
        if b.message.role == "assistant"
    ][-1]
    assert bubble.message.content.startswith("你好呀！")
    assert not bubble.message.content.endswith("▌")  # 光标已移除
    assert not bubble.message.streaming


def test_stream_chunk_grows_bubble_content(window, qtbot):
    page = window.chat_page
    page.chat_vm.send("这是个问题？")
    qtbot.waitUntil(lambda: page.chat_vm.is_generating, timeout=3000)
    # 流式期间内容逐步增长
    lengths = []
    stream_id = page._active_stream_msg_id
    bubble = page.chat_area._bubbles[stream_id]
    for _ in range(8):
        qtbot.wait(20)
        lengths.append(len(bubble.message.content))
    _wait_idle(qtbot, page)
    assert max(lengths) >= 1
    assert not page.chat_vm.is_generating


def test_stop_generation(window, qtbot):
    page = window.chat_page
    service = page.chat_vm._service
    service.chunk_delay_ms = 400  # 拉长流式便于取消
    page.chat_vm.send("请多聊几句你好")
    qtbot.waitUntil(lambda: page.chat_vm.is_generating, timeout=3000)
    assert page.input_bar._stop_btn.isVisible()
    stream_id = page._active_stream_msg_id
    from PySide6.QtCore import Qt
    qtbot.mouseClick(page.input_bar._stop_btn, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not page.chat_vm.is_generating, timeout=5000)
    bubble = page.chat_area._bubbles[stream_id]
    assert not bubble.message.content.endswith("▌")
    assert not bubble.message.streaming
    assert not page.input_bar._stop_btn.isVisible()


def test_send_blocked_while_generating(window, qtbot):
    page = window.chat_page
    service = page.chat_vm._service
    service.chunk_delay_ms = 200
    assert page.chat_vm.send("你好")
    qtbot.waitUntil(lambda: page.chat_vm.is_generating, timeout=3000)
    assert not page.chat_vm.send("第二条")  # 生成中拒绝发送
    assert not page.input_bar._send_btn.isEnabled()
    _wait_idle(qtbot, page, timeout=20000)
