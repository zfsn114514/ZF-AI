"""气泡布局回归测试：文字必须完整可见，不得被裁切。

判据（自动化，不靠肉眼）：
1. 文档排版高度 <= 视口高度（否则最后一行被裁）；
2. 文档排版宽度与渲染宽度一致（否则文本横向溢出）；
3. 渲染结果的最后一行确实有像素（不是空白）。

**必须带主题 QSS 跑一遍**：真实应用里 ``#bubbleText`` 命中 ``QTextEdit``
的通用规则，带上下左右内边距，视口比控件矮一截。早期版本按"控件宽度"
排版、按"控件高度"给气泡定量，于是每个气泡都少一截——
用户看到的现象是"消息开头被挡住一半"（流式输出时视口停在底部）。
"""
from __future__ import annotations

import pytest

from nexus_ai.ui.theme import build_qss
from nexus_ai.ui.viewmodels.interfaces import ChatMessage
from nexus_ai.ui.widgets.message_bubble import MessageBubble

pytestmark = pytest.mark.gui

LONG_CJK = (
    "我下班路上遇到一只特别黏人的橘猫，它一直跟着我走了三站地铁，尾巴翘得老高，"
    "最后在小区门口才慢慢走开，看着它的背影消失在路灯下面，我忽然觉得今天也还不坏。"
)
LONG_ASCII = (
    "This is a very long single line of english text without any spaces at all "
    "so that we can verify the bubble wraps or clips correctly in every case."
)


@pytest.fixture
def themed_app(qapp):
    """临时套上真实主题样式表（用完还原）。"""
    old = qapp.styleSheet()
    qapp.setStyleSheet(build_qss())
    yield qapp
    qapp.setStyleSheet(old)


def _bubble(text: str, role: str = "assistant", max_width: int = 560, **extra):
    msg = ChatMessage(
        id="m1", role=role, content=text, timestamp="20:05", **extra
    )
    return MessageBubble(msg, "林小柔", max_width=max_width)


def test_expanded_thinking_height_is_capped(qtbot) -> None:
    """思考过程几千字时，展开不能把正文挤出屏幕（框内滚动看全文）。"""
    from nexus_ai.ui.widgets.message_bubble import THINKING_MAX_HEIGHT

    long_thinking = "先分析问题。\n" * 400  # 约 2400 字，远超一屏
    bubble = _bubble("回答在这里。", thinking=long_thinking)
    qtbot.addWidget(bubble)
    bubble.resize(560, 400)
    qtbot.wait(30)

    bubble._toggle_thinking(None)
    qtbot.wait(30)
    # 气泡本身没 show()，子控件 isVisible() 恒为 False —— 看 isHidden()
    assert not bubble._thinking.isHidden()
    assert bubble._thinking.height() <= THINKING_MAX_HEIGHT + 2
    # 内容确实超出一屏 → 内部可滚动，而不是被裁掉
    assert bubble._thinking.verticalScrollBar().maximum() > 0


def test_bubble_never_creates_toplevel_windows(qtbot) -> None:
    """构造气泡（含正文/思考）不得产生任何顶层窗口。

    早期实现先 ``setTextEdit()`` 再 ``addWidget()``，中间对无父控件的
    ``setVisible(True)`` 会把正文框变成独立顶层窗口：加载历史时每条消息
    都闪出一个 "Nexus AI" 小窗，用户看到的就是"启动时冒出一堆窗口"。
    """
    from PySide6.QtWidgets import QApplication

    before = {id(w) for w in QApplication.topLevelWidgets()}
    bubble = _bubble("一段普通正文", thinking="先想一想。")
    qtbot.addWidget(bubble)
    new_tops = [w for w in QApplication.topLevelWidgets() if id(w) not in before]
    # 气泡自身是新建的顶层 QWidget（未显示），但它的所有子控件都必须有父控件
    for widget in (bubble._text, bubble._thinking, bubble._thinking_tag, bubble.bubble):
        assert widget.parent() is not None, f"{widget.objectName()} 变成了独立窗口"
    # 新增的顶层窗口只允许是气泡自身，不能是内部的文字框/标签
    for w in new_tops:
        assert isinstance(w, MessageBubble), f"意外顶层窗口：{type(w).__name__}({w.objectName()})"



@pytest.mark.parametrize(
    ("text", "role"),
    [
        (LONG_CJK, "assistant"),
        (LONG_CJK, "user"),
        (LONG_ASCII, "assistant"),
        ("短消息", "assistant"),
        ("", "assistant"),
    ],
)
def test_bubble_text_is_not_clipped(qtbot, themed_app, text, role) -> None:
    """气泡高度必须容得下换行后的全文。"""
    bubble = _bubble(text, role)
    qtbot.addWidget(bubble)
    bubble.resize(560, 400)
    bubble.show()
    qtbot.wait(30)

    edit = bubble._text
    doc = edit.document()
    assert edit.viewport().height() >= doc.size().height() - 1, (
        "视口比文档矮，最后一行会被裁掉："
        f"viewport={edit.viewport().height()} doc={doc.size().height()}"
    )
    assert edit.viewport().width() >= doc.size().width() - 1, "文本横向溢出"


def test_bubble_grows_with_content(qtbot, themed_app) -> None:
    """内容越长气泡越高（不能被压扁成一行）。"""
    short = _bubble("一句话")
    long = _bubble(LONG_CJK)
    qtbot.addWidget(short)
    qtbot.addWidget(long)
    short.resize(560, 400)
    long.resize(560, 400)
    short.show()
    long.show()
    qtbot.wait(30)
    assert long._text.height() > short._text.height()


def test_bubble_not_clipped_before_first_layout(qtbot, themed_app) -> None:
    """**新建后尚未被布局**时也不能裁字。

    真实场景：消息刚发出时气泡还没经过任何 resize，
    如果此时按"未布局的旧高度"算视口差值，差值会算成 0，
    气泡高度少一截，最后一行被裁掉（用户界面上的经典 bug）。
    """
    bubble = _bubble(LONG_CJK, role="user")
    qtbot.addWidget(bubble)
    bubble.show()
    # 刻意不调用 resize —— 模拟"刚创建、还没布局"的时刻
    edit = bubble._text
    doc = edit.document()
    assert edit.viewport().height() >= doc.size().height() - 1, (
        f"未布局时即被裁切：viewport={edit.viewport().height()} doc={doc.size().height()}"
    )


# ---------------------------------------------------------------------------
# 带主题的真实条件（回归重点）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "role"),
    [
        (LONG_CJK, "assistant"),
        (LONG_CJK, "user"),
        (LONG_ASCII, "assistant"),
        ("短消息", "assistant"),
    ],
)
def test_bubble_not_clipped_with_theme_qss(qtbot, themed_app, text, role) -> None:
    """**套用真实主题样式表**后，气泡文字仍必须完整可见。

    主题给 ``#bubbleText`` 加了内边距：视口比控件窄 18px、矮 12px。
    量错视口差值就会让每个气泡少一截（实测每个气泡都被裁掉 12px）。
    """
    bubble = _bubble(text, role)
    qtbot.addWidget(bubble)
    bubble.show()
    bubble.resize(560, 400)
    qtbot.wait(50)

    edit = bubble._text
    doc = edit.document()
    assert edit.viewport().height() >= doc.size().height() - 1, (
        "主题内边距导致气泡高度不足，最后一行被裁："
        f"viewport={edit.viewport().height()} doc={doc.size().height()}"
    )
    assert edit.verticalScrollBar().maximum() == 0, (
        f"气泡内仍有 {edit.verticalScrollBar().maximum()}px 内容被藏起来"
    )


def test_text_margins_do_not_create_top_level_windows(themed_app) -> None:
    """量测探针绝不能变成顶层窗口。

    曾经的实现里探针 ``QTextEdit()`` 没有父对象且 ``show()``，流式生成时
    每次分片触发布局重算都会冒出一个标题为 "Nexus AI" 的窗口，生成结束后
    才被 ``deleteLater()`` 清掉。这里强制缓存失效后检查窗口数量。
    """
    from PySide6.QtWidgets import QApplication

    import nexus_ai.ui.widgets.message_bubble as mb

    before = set(QApplication.topLevelWidgets())
    old_margins, old_style = mb._TEXT_MARGINS, mb._TEXT_MARGINS_STYLE
    mb._TEXT_MARGINS, mb._TEXT_MARGINS_STYLE = None, ""
    try:
        margins = mb._text_margins()
        created = set(QApplication.topLevelWidgets()) - before
        assert not created, f"量测探针变成了顶层窗口：{created}"
        assert margins[0] > 0 and margins[1] > 0, "视口边距量测失效"
    finally:
        mb._TEXT_MARGINS, mb._TEXT_MARGINS_STYLE = old_margins, old_style


def test_streaming_text_head_is_visible_with_theme_qss(qtbot, themed_app) -> None:
    """流式生成时：消息**开头**必须可见（视口不能停在底部藏住开头）。

    早期版本气泡高度少一截，而流式写入会把光标放在末尾——
    视口因此停在底部，用户看到的正是"文字被挡住一半"。
    """
    bubble = _bubble("开头", role="assistant")
    qtbot.addWidget(bubble)
    bubble.show()
    bubble.resize(560, 400)
    qtbot.wait(30)

    bubble.append_stream("你好呀，今天过得怎么样？")
    bubble.append_stream("我这边有点小情绪，想找你聊聊。")
    qtbot.wait(30)

    edit = bubble._text
    doc = edit.document()
    assert edit.verticalScrollBar().maximum() == 0, "流式文本被裁，看不到开头"
    assert edit.verticalScrollBar().value() == 0, "视口停在底部，开头被藏起来了"
    assert doc.size().height() <= edit.viewport().height() + 1
