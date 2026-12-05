"""ChatServiceImpl.generate_unsolicited：不产生用户消息、追问先反思。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from nexus_ai.core.models import Character, ChatMessage
from nexus_ai.services.chat.repository import InMemoryChatRepository
from nexus_ai.services.chat.service import ChatRequestDefaults, ChatServiceImpl


class _Recorder:
    """替换 stream_chat：记录请求并按脚本逐次返回文本。"""

    def __init__(self, replies: list[str]):
        self.replies = replies
        self.requests: list[dict] = []

    def __call__(self, request, options, *, on_chunk, cancel_check, on_thinking=None):
        payload = [
            {"role": m.get("role"), "content": m.get("content")}
            for m in getattr(request, "messages", [])
        ]
        self.requests.append({"messages": payload, "max_tokens": request.max_tokens})
        text = self.replies[min(len(self.requests) - 1, len(self.replies) - 1)]
        on_chunk(text)
        return text


@pytest.fixture
def service(monkeypatch):
    repo = InMemoryChatRepository()
    repo.append("c1", ChatMessage(id="u1", role="user", content="在吗"))
    repo.append("c1", ChatMessage(id="a1", role="assistant", content="在的"))
    resolver = lambda cid: SimpleNamespace(
        base_url="http://localhost:1234/v1",
        api_key="k",
        model_id="m",
        temperature=0.7,
        max_tokens=512,
        web_search=False,
        deep_thinking=False,
        thinking_effort="low",
    )
    svc = ChatServiceImpl(
        repository=repo,
        character_provider=lambda cid: Character(id=cid, name="阿岚", persona="温柔的人"),
        defaults_resolver=resolver,
        defaults=ChatRequestDefaults(base_url="", api_key="", model_id=""),
    )
    recorder = _Recorder(["我泡了杯茶，忽然想起你。", "刚才在忙吗？不着急回。"])
    monkeypatch.setattr("nexus_ai.services.chat.service.stream_chat", recorder)
    return svc, repo, recorder


def test_first_nudge_is_short_and_has_no_user_turn(service) -> None:
    svc, repo, recorder = service
    message = svc.generate_unsolicited("c1", attempt=1, silence_minutes=60, sent_before=0)
    assert message is not None
    assert message.content == "我泡了杯茶，忽然想起你。"
    assert message.thinking == ""
    # 主动开口的指令进 system prompt，历史保持原样（不伪造用户新消息）
    payload = recorder.requests[-1]["messages"]
    assert payload[0]["role"] == "system"
    assert "主动开口" in payload[0]["content"]
    user_turns = [m for m in payload if m["role"] == "user"]
    assert [m["content"] for m in user_turns] == ["在吗"]
    # 落库后历史里只有一条新的 assistant，没有新增 user
    roles = [m.role for m in repo.get_history("c1")]
    assert roles == ["user", "assistant", "assistant"]


def test_followup_reflects_first_then_asks(service) -> None:
    svc, repo, recorder = service
    message = svc.generate_unsolicited("c1", attempt=2, silence_minutes=20, sent_before=1)
    assert message is not None
    assert message.thinking  # 反思写进 thinking
    assert len(recorder.requests) == 2  # 一次反思 + 一次正式追问
    # 反思请求的 max_tokens 被压短
    assert recorder.requests[0]["max_tokens"] <= 160


def test_missing_model_config_returns_none(monkeypatch) -> None:
    svc = ChatServiceImpl(
        repository=InMemoryChatRepository(),
        defaults_resolver=lambda cid: None,
        defaults=SimpleNamespace(base_url="", api_key="", model_id="", **{}),
    )
    assert svc.generate_unsolicited("c1", attempt=1) is None
