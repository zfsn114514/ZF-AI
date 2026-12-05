"""表情包：标签库、流式标记过滤、请求组装、聊天服务配图。"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

from nexus_ai.core.models import ChatMessage
from nexus_ai.services.chat.engine import build_chat_payload_messages
from nexus_ai.services.chat.repository import InMemoryChatRepository
from nexus_ai.services.chat.service import ChatRequestDefaults, ChatServiceImpl
from nexus_ai.services.memes import MemeLibrary


class _Settings:
    """最小设置服务（全部返回默认值）。"""

    def __init__(self, overrides: dict | None = None) -> None:
        self._values = dict(overrides or {})

    def get(self, key, default=None):
        return self._values.get(key, default)

    def set(self, key, value) -> None:
        self._values[key] = value


def test_library_reads_tags_and_images():
    lib = MemeLibrary()
    categories = lib.categories
    assert len(categories) >= 19
    assert "happy" in categories
    assert categories["happy"].label == "开心"
    assert categories["happy"].count > 0


def test_library_descriptor_marks_meme():
    lib = MemeLibrary()
    descriptor = lib.descriptor("happy")
    assert descriptor is not None
    assert descriptor["meme"] is True
    assert descriptor["category"] == "happy"
    assert Path(descriptor["path"]).is_file()


def test_filter_hides_marker_split_across_chunks():
    lib = MemeLibrary()
    flt = lib.make_filter()
    visible = "".join(
        [
            flt.feed("今天真开心"),
            flt.feed("&&ha"),
            flt.feed("ppy&&"),
            flt.feed("！"),
        ]
    )
    assert visible == "今天真开心！"
    assert flt.found == ["happy"]


def test_filter_accepts_chinese_label():
    flt = MemeLibrary().make_filter()
    assert flt.feed("好耶 &&开心&&") == "好耶 "
    assert flt.found == ["happy"]


def test_filter_keeps_unknown_marker_as_text():
    flt = MemeLibrary().make_filter()
    assert flt.feed("&&unknown&&嗨") == "&&unknown&&嗨"
    assert flt.found == []


def test_user_meme_becomes_text_hint_not_image():
    attachment = {
        "kind": "image",
        "mime": "image/png",
        "name": "happy.png",
        "path": "C:/fake/happy.png",
        "meme": True,
        "category": "happy",
        "caption": "开心（happy）",
    }
    messages = build_chat_payload_messages(
        None, [], "", attachments=[attachment]
    )
    user = messages[-1]
    assert user["role"] == "user"
    assert isinstance(user["content"], str)
    assert "[表情包] 开心（happy）" in user["content"]


def test_assistant_meme_image_not_sent_back_to_model():
    attachment = {
        "kind": "image",
        "mime": "image/png",
        "name": "happy.png",
        "path": "C:/fake/happy.png",
        "meme": True,
        "category": "happy",
        "caption": "开心（happy）",
    }
    history = [
        ChatMessage(id="u1", role="user", content="在吗"),
        ChatMessage(id="a1", role="assistant", content="在呀", attachments=[attachment]),
    ]
    messages = build_chat_payload_messages(None, history, "陪我聊聊")
    assistant = next(m for m in messages if m["role"] == "assistant")
    assert assistant["content"] == "在呀"


def test_service_attaches_random_meme_and_hides_marker(monkeypatch):
    import nexus_ai.services.chat.service as service_module

    def fake_stream(request, options, on_chunk, cancel_check=None, **kwargs):
        text = "好呀，今天真开心&&happy&&"
        for piece in ["好呀，今天真开心", "&&happy&&"]:
            on_chunk(piece)
        return text

    monkeypatch.setattr(service_module, "stream_chat", fake_stream)

    service = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(
            base_url="http://127.0.0.1:1/v1", api_key="k", model_id="m"
        ),
        settings=_Settings(),
    )
    chunks: list[str] = []
    finished = threading.Event()
    result: dict = {}

    def _finished(message) -> None:
        result["message"] = message
        finished.set()

    service.send_message(
        "c1",
        [],
        "今天好开心",
        on_chunk=chunks.append,
        on_finished=_finished,
        on_error=lambda err: result.setdefault("error", err),
    )

    assert finished.wait(5)
    assert "error" not in result
    assert "".join(chunks) == "好呀，今天真开心"
    message = result["message"]
    assert message.content == "好呀，今天真开心"
    assert len(message.attachments) == 1
    assert message.attachments[0]["category"] == "happy"
    assert message.attachments[0]["meme"] is True


def test_service_respects_character_switch(monkeypatch):
    import nexus_ai.services.chat.service as service_module

    def fake_stream(request, options, on_chunk, cancel_check=None, **kwargs):
        on_chunk("只说文字")
        return "只说文字"

    monkeypatch.setattr(service_module, "stream_chat", fake_stream)

    service = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(
            base_url="http://127.0.0.1:1/v1", api_key="k", model_id="m"
        ),
        settings=_Settings({"meme.enabled.c1": False}),
    )
    finished = threading.Event()
    result: dict = {}

    service.send_message(
        "c1",
        [],
        "你好",
        on_chunk=lambda _d: None,
        on_finished=lambda m: (result.update(message=m), finished.set()),
        on_error=lambda err: result.setdefault("error", err),
    )

    assert finished.wait(5)
    assert "error" not in result
    assert result["message"].content == "只说文字"
    assert result["message"].attachments == []
