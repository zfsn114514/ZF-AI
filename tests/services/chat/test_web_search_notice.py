"""联网搜索失败必须对用户可见。

用户是**主动打开**"联网搜索"开关的。如果这次其实没搜（模型不支持工具调用 /
搜索服务不通），却只字不提，用户拿到的就是模型凭记忆编出来的答案——
比明说"没搜到"糟糕得多。
"""
from __future__ import annotations

import threading

import pytest

from nexus_ai.services.chat.repository import InMemoryChatRepository
from nexus_ai.services.chat.service import (
    ChatRequestDefaults,
    ChatServiceImpl,
    _web_search_notice,
)


class _SearchStub:
    """最小搜索服务替身（本用例只关心"探针失败"这条路径）。"""

    def search_safe(self, query: str, limit: int = 5):
        return [], "不该被调用"

    def format_for_prompt(self, results) -> str:
        return ""


def _service() -> ChatServiceImpl:
    defaults = ChatRequestDefaults(
        base_url="http://127.0.0.1:1/v1",
        api_key="",
        model_id="test-model",
        web_search=True,
    )
    return ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=defaults,
        character_provider=lambda _cid: None,
        search_service=_SearchStub(),
    )


def test_notice_mentions_model_does_not_support_tools():
    exc = RuntimeError(
        '模型服务返回错误（HTTP 400）：{"error":{"message":"x does not support tools"}}'
    )
    notice = _web_search_notice(exc)
    assert "没有联网" in notice
    assert "不支持工具调用" in notice


def test_notice_mentions_auth_failure():
    notice = _web_search_notice(RuntimeError("HTTP 401 Unauthorized"))
    assert "没有联网" in notice
    assert "API Key" in notice


def test_notice_has_generic_fallback():
    notice = _web_search_notice(RuntimeError("连接被拒绝"))
    assert "没有联网" in notice
    assert "连接被拒绝" in notice


def test_search_probe_failure_is_shown_to_user(monkeypatch):
    """探针失败时，回复里必须出现"本次没有联网"的提示。"""
    import nexus_ai.services.chat.service as service_module

    def _boom(*_args, **_kwargs):
        raise RuntimeError("HTTP 400 does not support tools")

    monkeypatch.setattr(service_module, "complete_chat", _boom)

    def _fake_stream(request, options, on_chunk=None, cancel_check=None, **kwargs):
        text = "这是模型凭记忆写的内容。"
        if on_chunk is not None:
            on_chunk(text)
        return text

    # 流式请求也走同一个失败路径
    monkeypatch.setattr(service_module, "stream_chat", _fake_stream)

    svc = _service()
    chunks: list[str] = []
    finished = threading.Event()
    errors: list[str] = []

    svc.send_message(
        "c1",
        [],
        "今天天气怎么样",
        on_chunk=chunks.append,
        on_finished=lambda _m: finished.set(),
        on_error=errors.append,
    )
    assert finished.wait(timeout=5.0)
    assert not errors

    reply = "".join(chunks)
    assert "没有联网" in reply, f"回复里没有告知用户没联网：{reply[:200]!r}"
    assert "凭记忆写的内容" in reply
