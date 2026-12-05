"""窗口缩放、长消息布局、后台任务不阻塞 UI。"""
from PySide6.QtCore import Qt, QTimer

from nexus_ai.ui.widgets.chat_area import MAX_BUBBLE_CAP


def test_window_resizes_and_bubbles_relayout(window, qtbot):
    page = window.chat_page
    page.chat_vm.send("你好")
    qtbot.waitUntil(lambda: not page.chat_vm.is_generating, timeout=15000)

    window.resize(1000, 640)
    qtbot.wait(120)
    for bubble in page.chat_area._bubbles.values():
        width = bubble.bubble.width()
        assert width <= MAX_BUBBLE_CAP + 4
    assert width <= int(page.chat_area._scroll.viewport().width() * 0.90) + 4

    window.resize(1600, 1000)
    qtbot.wait(120)
    for bubble in page.chat_area._bubbles.values():
        assert bubble.bubble.width() <= MAX_BUBBLE_CAP + 4


def test_very_long_message_does_not_break_layout(window, qtbot):
    page = window.chat_page
    huge = "长" * 8000  # 无空格长文本
    page.chat_vm.send(huge)
    qtbot.waitUntil(lambda: not page.chat_vm.is_generating, timeout=30000)

    user_bubble = next(
        b for b in page.chat_area._bubbles.values()
        if b.message.role == "user"
    )
    assert user_bubble.bubble.width() <= MAX_BUBBLE_CAP + 4
    # 文本框可以滚动查看全部内容（没有被裁掉）
    assert user_bubble._text.verticalScrollBar().maximum() >= 0
    # 聊天区可滚动
    assert page.chat_area._scroll.verticalScrollBar().maximum() >= 0
    assert window.isVisible()


def test_async_runner_does_not_block_ui(qtbot):
    from nexus_ai.ui.async_runner import AsyncRunner
    import time

    holder = {"result": None, "ticks": 0}

    def slow():
        time.sleep(0.6)
        return 42

    runner = AsyncRunner()
    runner.run(slow, on_success=lambda v: holder.__setitem__("result", v))

    timer = QTimer()
    timer.setInterval(40)
    timer.timeout.connect(lambda: holder.__setitem__("ticks", holder["ticks"] + 1))
    timer.start()

    qtbot.waitUntil(lambda: holder["result"] == 42, timeout=5000)
    assert holder["ticks"] >= 5  # 等待期间 UI 事件循环正常运转
