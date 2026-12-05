"""聊天区自动滚动到���部的回归测试。

回归背景
--------
1. 流式输出时气泡不断变高，滚动条最大值跟着涨。用
   ``value >= max - 60`` 判断"用户是否在上翻"会把**内容变高**误判成
   用户上翻，于是自动跟随在第一个长回复中途就停掉——最后一条回复露不全。
2. 气泡变高后布局要等事件循环重算，此刻滚动条最大值还是旧的，
   立即设 value 会停在半截。

两条都靠 ``ChatArea._follow`` + 延迟贴底解决。
"""
from __future__ import annotations

from nexus_ai.ui.viewmodels.interfaces import ChatMessage
from nexus_ai.ui.widgets.chat_area import ChatArea


def _msg(idx: int, content: str, role: str = "assistant") -> ChatMessage:
    return ChatMessage(id=f"m{idx}", role=role, content=content, timestamp="00:00")


def _bar(area: ChatArea):
    return area._scroll.verticalScrollBar()


def test_follows_bottom_while_streaming_grows(qtbot):
    """流式增长过程中始终贴底（内容变高不得中断跟随）。"""
    area = ChatArea("星尘", "#5B8DEF")
    area.resize(600, 300)
    area.show()
    qtbot.addWidget(area)

    area.add_message(_msg(1, "短"))
    qtbot.wait(20)

    for i in range(2, 12):
        area.append_chunk("m1", "很长的一段回复内容" * 20)
        qtbot.wait(10)
        bar = _bar(area)
        assert bar.value() == bar.maximum(), f"第 {i} 段之后没有贴底"


def test_scrolls_to_bottom_after_long_reply(qtbot):
    """一条长回复结束后，最后一句必须完整可见（滚动条贴底）。"""
    area = ChatArea("星尘", "#5B8DEF")
    area.resize(600, 300)
    area.show()
    qtbot.addWidget(area)

    for i in range(1, 6):
        area.add_message(_msg(i, "消息内容" * 200, role="user" if i % 2 else "assistant"))
    qtbot.wait(30)

    bar = _bar(area)
    assert bar.value() == bar.maximum()


def test_new_messages_after_loaded_history_stay_at_bottom(qtbot):
    """发送消息会重绘虚拟历史，重绘后仍需滚到最新回复。"""
    area = ChatArea("星尘", "#5B8DEF")
    area.resize(600, 300)
    area.show()
    qtbot.addWidget(area)

    history = [
        _msg(i, f"历史消息 {i} " + "内容" * 80, "user" if i % 2 else "assistant")
        for i in range(1, 8)
    ]
    area.load_history(history)
    qtbot.wait(40)

    area.add_message(_msg(8, "最新用户消息 " + "内容" * 80, "user"))
    area.add_message(_msg(9, "最新回复 " + "答复" * 120))
    qtbot.wait(60)

    bar = _bar(area)
    assert bar.maximum() > 0
    assert bar.value() == bar.maximum()
    assert area._bubbles["m9"].isVisible()


def test_discarded_bubbles_never_become_visible_windows(qtbot):
    """重建/清空历史时，被移除的气泡不能闪成顶层窗口。

    回归背景：气泡带 QGraphicsOpacityEffect 淡入动画，清除历史时若直接
    ``setParent(None)``，仍可见的气泡会被 Qt 提升成顶层窗口（标题为应用名
    "Nexus AI"），并持续到 ``deleteLater()`` 才消失。点击发送会触发历史
    重建，于是屏幕上冒出一堆窗口。
    """
    from PySide6.QtWidgets import QApplication

    area = ChatArea("星尘", "#5B8DEF")
    area.resize(600, 300)
    area.show()
    qtbot.addWidget(area)

    for i in range(1, 6):
        area.add_message(_msg(i, "消息内容" * 120, role="user" if i % 2 else "assistant"))
    qtbot.wait(30)

    known = set(QApplication.topLevelWidgets())
    area.clear_messages()
    # 淡入动画 150ms；其间多次驱动事件循环，确保"闪窗口"若有机会发生就会发生
    for _ in range(12):
        qtbot.wait(20)

    leaked = [w for w in QApplication.topLevelWidgets() if w not in known and w.isVisible()]
    assert not leaked, f"清除历史后出现可见的顶层窗口：{leaked}"


def test_user_scroll_up_stops_following(qtbot):
    """用户主动上翻后，流式更新不再把视图拽回底部。"""
    area = ChatArea("星尘", "#5B8DEF")
    area.resize(600, 300)
    area.show()
    qtbot.addWidget(area)

    for i in range(1, 8):
        area.add_message(_msg(i, "消息内容" * 500, role="user" if i % 2 else "assistant"))
    qtbot.wait(60)

    bar = _bar(area)
    assert bar.maximum() > 0
    bar.setValue(0)  # 模拟用户滚到顶
    area._on_user_scroll(0)

    area.append_chunk("1", "新内容")
    qtbot.wait(20)
    assert _bar(area).value() == 0, "用户上翻后不应被拽回底部"
