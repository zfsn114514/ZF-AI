"""分段回复与角色主动开口的界面联动。"""
from __future__ import annotations

import time
import uuid

from nexus_ai.core.models import ChatMessage

LONG_REPLY = (
    "今天路过一家很旧的书店，门口的风铃一直在响。"
    "我忽然想起你说过喜欢这种慢吞吞的地方，就在门口站了一会儿。"
    "后来买了本旧诗集，纸的味道很像你说的那种老房子。"
    "回来的路上下了点小雨，我把书护在怀里，居然有点开心。"
    "路过面包店的时候又想起你上次说想吃可颂，就顺手买了两个。"
    "结果走到家才发现，我一个人其实吃不了这么多。"
    "你现在在忙吗？要是累了就早点休息，别硬撑着。"
    "书我先替你留着，等你想看的时候随时来拿。"
    "对了，今天店里那只很胖的猫一直趴在我的包上，怎么赶都不走。"
    "老板说它最近总这样，大概是天冷了在找暖和的地方。"
    "我走的时候它还跟着我到了门口，最后又自己回去了，特别好笑。"
    "要是你在的话，大概会蹲下来摸它半天吧。"
    "不说了，我去把书擦一擦，潮气有点重。"
)


class _LongReplyChat:
    """最简 ChatService：一次给完整长回复。"""

    def __init__(self, reply: str = LONG_REPLY):
        self.reply = reply
        self.records: list[ChatMessage] = []

    def send_message(
        self,
        character_id,
        history,
        text,
        *,
        on_chunk,
        on_finished,
        on_error,
        attachments=None,
        on_thinking=None,
        persist_history=True,
    ):
        message = ChatMessage(
            id=uuid.uuid4().hex[:12],
            role="assistant",
            content=self.reply,
            timestamp=time.strftime("%H:%M"),
        )
        on_chunk(self.reply)
        on_finished(message)
        return "gen-1"

    def cancel_generation(self, gen_id=None):
        return None

    def get_history(self, character_id):
        return []

    def clear_history(self, character_id):
        return None

    def record_voice_message(self, character_id, message, *, update=False):
        self.records.append(message)


def _assistant_messages(vm) -> list:
    return [m for m in vm.messages if m.role == "assistant" and m.content.strip()]


def test_long_reply_is_delivered_as_multiple_messages(window, qtbot) -> None:
    vm = window.chat_vm
    vm._service = _LongReplyChat()
    vm.set_segmentation(True, max_segments=4)
    base = len(_assistant_messages(vm))

    vm.send("在吗")
    qtbot.waitUntil(lambda: len(_assistant_messages(vm)) - base >= 2, timeout=3000)
    qtbot.wait(400)  # 等最后一段的定时器收尾

    parts = _assistant_messages(vm)[base:]
    assert 2 <= len(parts) <= 4
    assert all(p.content.strip() for p in parts)
    # 分段内容拼起来应覆盖原文的主要信息（顺序不变）
    assert LONG_REPLY.startswith(parts[0].content[:20])
    # 后段不应带流式/错误标记
    for part in parts:
        assert not part.streaming
        assert not part.error
    # 持久化被调用（首段 update、后段 append）
    assert vm._service.records


def test_segmentation_off_keeps_single_reply(window, qtbot) -> None:
    vm = window.chat_vm
    vm._service = _LongReplyChat()
    vm.set_segmentation(False)
    base = len(_assistant_messages(vm))

    vm.send("在吗")
    qtbot.waitUntil(lambda: not vm.is_generating, timeout=3000)
    qtbot.wait(50)

    parts = _assistant_messages(vm)[base:]
    assert len(parts) == 1
    assert parts[0].content == LONG_REPLY


def test_proactive_message_inserts_into_current_chat(window) -> None:
    current = window.chat_vm.current_character
    assert current is not None
    before = window.chat_page.chat_area.bubble_count()

    message = ChatMessage(id="proactive-1", role="assistant", content="刚才看到晚霞，想起你。")
    window.chat_page.apply_proactive_message(current.id, message)

    assert window.chat_page.chat_area.bubble_count() == before + 1
    assert any(m.id == "proactive-1" for m in window.chat_vm.messages)
    # 重复投递同一条不会重复上屏
    window.chat_page.apply_proactive_message(current.id, message)
    assert window.chat_page.chat_area.bubble_count() == before + 1


def test_proactive_message_for_other_character_marks_unread(window) -> None:
    characters = window.character_vm.characters
    assert len(characters) >= 2
    other = characters[1]
    message = ChatMessage(id="proactive-2", role="assistant", content="你最近还好吗？")

    window.chat_page.apply_proactive_message(other.id, message)

    assert window.chat_page.sidebar.unread_count(other.id) == 1
    # 切到该角色后未读清零
    window.chat_page.sidebar.character_selected.emit(other.id)
    assert window.chat_page.sidebar.unread_count(other.id) == 0
