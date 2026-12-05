"""ChatServiceImpl 集成测试：回调顺序、取消收敛、落库、单任务、错误路径。"""
import threading
import time

import pytest

from nexus_ai.services.chat.service import ChatRequestDefaults, ChatServiceImpl
from nexus_ai.services.chat.repository import InMemoryChatRepository
from nexus_ai.ui.viewmodels.interfaces import (
    Character,
    ChatMessage,
    ChatService,
)

from fake_server import CHUNK_DELAY, EXPECTED_API_KEY

FULL_TEXT = "你好，很高兴见到你"


def _service(server, **defaults_overrides) -> ChatServiceImpl:
    defaults = ChatRequestDefaults(
        base_url=server.base_url,
        api_key=defaults_overrides.pop("api_key", EXPECTED_API_KEY),
        model_id=defaults_overrides.pop("model_id", "test-model"),
        **defaults_overrides,
    )
    return ChatServiceImpl(
        InMemoryChatRepository(), defaults=defaults,
        character_provider=lambda _cid: None,
    )


def _wait(event: threading.Event, timeout: float = 5.0) -> bool:
    return event.wait(timeout)


@pytest.mark.requires_network
def test_streaming_callbacks_and_persistence(sse_server):
    svc = _service(sse_server)
    assert isinstance(svc, ChatService)

    chunks: list[str] = []
    finished = threading.Event()
    errors: list[str] = []

    gen = svc.send_message(
        "c1", svc.get_history("c1"), "normal",
        on_chunk=chunks.append,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    assert gen  # send_message 立即返回 generation_id

    assert _wait(finished)
    assert not errors
    # 回调顺序与完整内容
    assert "".join(chunks) == FULL_TEXT

    history = svc.get_history("c1")
    assert [m.role for m in history] == ["user", "assistant"]
    assert history[0].content == "normal"
    assert history[1].content == FULL_TEXT
    assert history[1].streaming is False


@pytest.mark.requires_network
def test_degenerate_repetition_is_truncated_and_persisted(sse_server):
    """正文复读 → 只保留重复开头之前的内容，且落库内容一致（不是 6 遍）。"""
    svc = _service(sse_server)
    finished = threading.Event()
    errors: list[str] = []
    result: dict = {}

    def _on_finished(message) -> None:
        result["message"] = message
        finished.set()

    svc.send_message(
        "c1", svc.get_history("c1"), "repeat",
        on_chunk=lambda _d: None,
        on_finished=_on_finished,
        on_error=errors.append,
    )

    assert _wait(finished)
    assert not errors
    message = result["message"]
    assert message.content == "你好呀，今天过得怎么样？"
    assert "今天天气不错" not in message.content
    assert svc.get_history("c1")[-1].content == message.content


@pytest.mark.requires_network
def test_thinking_loop_falls_back_to_direct_answer(sse_server):
    """思考里复读 → 中止思考 + 关推理重试，用户仍拿到正文（不无限思考）。"""
    svc = _service(sse_server, deep_thinking=True)
    finished = threading.Event()
    errors: list[str] = []
    result: dict = {}

    def _on_finished(message) -> None:
        result["message"] = message
        finished.set()

    svc.send_message(
        "c1", svc.get_history("c1"), "think_loop",
        on_chunk=lambda _d: None,
        on_finished=_on_finished,
        on_error=errors.append,
        on_thinking=lambda _t: None,
    )

    assert _wait(finished)
    assert not errors
    message = result["message"]
    assert message.content == FULL_TEXT
    # 思考内容按重复开头截断，不会把 8 遍原样留着
    assert message.thinking.count("让我再想想这个问题") <= 2


@pytest.mark.slow
@pytest.mark.requires_network
def test_cancel_converges_fast_with_partial_content(sse_server):
    svc = _service(sse_server)
    chunks: list[str] = []
    finished = threading.Event()
    errors: list[str] = []

    gen = svc.send_message(
        "c1", [], "slow",
        on_chunk=chunks.append,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    # 等到第一个分片（说明流已建立）
    deadline = time.monotonic() + 5
    while not chunks and time.monotonic() < deadline:
        time.sleep(0.01)
    assert chunks, "应在超时前收到至少一个分片"

    t0 = time.monotonic()
    svc.cancel_generation(gen)
    assert _wait(finished, timeout=2.0), "取消后必须回调一次 on_finished"
    latency = time.monotonic() - t0
    assert latency < 0.2, f"取消延迟 {latency*1000:.0f}ms 超过 200ms"

    assert not errors
    history = svc.get_history("c1")
    assistant = history[-1]
    assert assistant.streaming is False
    assert assistant.content == "".join(chunks)  # 半截内容保留为已取消状态
    assert assistant.error == "已取消"


@pytest.mark.requires_network
def test_401_on_error_chinese_and_no_partial_persist(sse_server):
    svc = _service(sse_server, api_key="bad-key")
    chunks: list[str] = []
    finished = threading.Event()
    errors: list[str] = []

    svc.send_message(
        "c1", [], "normal",
        on_chunk=chunks.append,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    deadline = time.monotonic() + 5
    while not errors and time.monotonic() < deadline:
        time.sleep(0.01)
    assert errors, "应在超时前收到 on_error"
    assert len(errors) == 1
    assert "401" in errors[0]
    assert not chunks
    # 不落库半截消息：assistant 占位被移除，用户消息保留
    roles = [m.role for m in svc.get_history("c1")]
    assert roles == ["user"]


@pytest.mark.slow
@pytest.mark.requires_network
def test_first_byte_timeout_yields_chinese_error(sse_server):
    from nexus_ai.services.chat.client import StreamOptions

    svc2 = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(
            base_url=sse_server.base_url,
            api_key=EXPECTED_API_KEY,
            model_id="test-model",
        ),
        stream_options=StreamOptions(
            connect_timeout=5, first_byte_timeout=0.4, max_retries=0
        ),
    )
    finished = threading.Event()
    errors: list[str] = []
    svc2.send_message(
        "c1", [], "stall",
        on_chunk=lambda _d: None,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    deadline = time.monotonic() + 6
    while not errors and time.monotonic() < deadline:
        time.sleep(0.01)
    assert errors and len(errors) == 1 and "超时" in errors[0]
    assert [m.role for m in svc2.get_history("c1")] == ["user"]


@pytest.mark.requires_network
def test_new_message_cancels_previous_generation(sse_server):
    svc = _service(sse_server)
    first_finished = threading.Event()
    second_finished = threading.Event()
    first_chunks: list[str] = []
    second_chunks: list[str] = []

    gen1 = svc.send_message(
        "c1", [], "slow",
        on_chunk=first_chunks.append,
        on_finished=lambda m: first_finished.set(),
        on_error=lambda e: None,
    )
    deadline = time.monotonic() + 5
    while not first_chunks and time.monotonic() < deadline:
        time.sleep(0.01)
    assert first_chunks

    # 同角色新任务：旧任务自动取消
    gen2 = svc.send_message(
        "c1", svc.get_history("c1"), "normal",
        on_chunk=second_chunks.append,
        on_finished=lambda m: second_finished.set(),
        on_error=lambda e: None,
    )
    assert gen2 != gen1
    assert _wait(first_finished, timeout=2), "旧任务应收敛为 on_finished"
    assert _wait(second_finished, timeout=5)

    # 最终历史：旧占位 + 新一轮（user/assistant）
    history = svc.get_history("c1")
    assert history[-1].content == FULL_TEXT
    assert history[-1].streaming is False


@pytest.mark.requires_network
def test_cancel_after_completion_is_noop(sse_server):
    svc = _service(sse_server)
    finished = threading.Event()
    count = {"finished": 0}

    def on_finished(_m):
        count["finished"] += 1
        finished.set()

    gen = svc.send_message(
        "c1", [], "normal",
        on_chunk=lambda _d: None,
        on_finished=on_finished,
        on_error=lambda e: None,
    )
    assert _wait(finished)
    time.sleep(0.05)
    svc.cancel_generation(gen)  # 已结束：不应再次回调
    time.sleep(0.1)
    assert count["finished"] == 1


@pytest.mark.requires_network
def test_character_provider_injects_persona(sse_server):
    ch = Character(id="c1", name="阿尔法", persona="理性冷静", greeting="系统在线")
    svc = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(
            base_url=sse_server.base_url, api_key=EXPECTED_API_KEY, model_id="test-model"
        ),
        character_provider=lambda cid: ch if cid == "c1" else None,
    )
    # 正常流：不关心回复内容，只验证注入后链路可用
    finished = threading.Event()
    errors: list[str] = []
    svc.send_message(
        "c1", [], "normal",
        on_chunk=lambda _d: None,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    assert _wait(finished)
    assert not errors


@pytest.mark.requires_network
def test_local_endpoint_sends_reasoning_effort_none(sse_server):
    """本机端点默认关掉推理模型的长思考：一次请求就拿到正文。"""
    svc = _service(sse_server)
    finals: list[ChatMessage] = []
    errors: list[str] = []
    finished = threading.Event()

    def on_finished(message: ChatMessage) -> None:
        finals.append(message)
        finished.set()

    svc.send_message(
        "c1", [], "thinking_only",
        on_chunk=lambda _d: None,
        on_finished=on_finished,
        on_error=errors.append,
    )

    assert _wait(finished)
    assert not errors
    assert finals and finals[0].content == FULL_TEXT
    # 关键：第一次请求就带上了 reasoning_effort=none（否则只会拿到思考过程）
    assert sse_server.state.requests[0].get("reasoning_effort") == "none"
    assert sse_server.state.request_count.get("thinking_only") == 1


def test_empty_reply_retries_without_thinking(monkeypatch):
    """远端端点不吃 reasoning_effort：正文为空时自动关推理重试一次。"""
    calls: list[dict] = []

    def fake_stream_chat(request, options, on_chunk, cancel_check=None, **_kw):
        calls.append(dict(request.extra_params))
        if len(calls) == 1:
            return ""  # 只有思考过程，正文为空
        on_chunk(FULL_TEXT)
        return FULL_TEXT

    monkeypatch.setattr(
        "nexus_ai.services.chat.service.stream_chat", fake_stream_chat
    )
    svc = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(
            base_url="https://api.example.com/v1", api_key="k", model_id="m"
        ),
    )
    finals: list[ChatMessage] = []
    errors: list[str] = []
    finished = threading.Event()

    def on_finished(message: ChatMessage) -> None:
        finals.append(message)
        finished.set()

    svc.send_message(
        "c1", [], "hi",
        on_chunk=lambda _d: None,
        on_finished=on_finished,
        on_error=errors.append,
    )

    assert _wait(finished), "空正文后应自动重试"
    assert not errors
    assert finals and finals[0].content == FULL_TEXT
    assert len(calls) == 2
    assert calls[1].get("reasoning_effort") == "none"
    assert [m.role for m in svc.get_history("c1")] == ["user", "assistant"]


def test_empty_reply_retries_even_with_deep_thinking(monkeypatch):
    """开了深度思考但思考吃光预算时，也要兜底出正文。"""
    calls: list[dict] = []

    def fake_stream_chat(request, options, on_chunk, cancel_check=None, **_kw):
        calls.append({"deep": request.deep_thinking, **request.extra_params})
        if len(calls) == 1:
            return ""
        on_chunk(FULL_TEXT)
        return FULL_TEXT

    monkeypatch.setattr(
        "nexus_ai.services.chat.service.stream_chat", fake_stream_chat
    )
    svc = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(
            base_url="https://api.example.com/v1",
            api_key="k",
            model_id="m",
            deep_thinking=True,
        ),
    )
    finished = threading.Event()
    errors: list[str] = []
    svc.send_message(
        "c1", [], "hi",
        on_chunk=lambda _d: None,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    assert _wait(finished), "深度思考也应兜底重试"
    assert not errors
    assert len(calls) == 2
    assert calls[0]["deep"] is True          # 第一次尊重用户设置
    assert calls[1]["deep"] is False         # 兜底那次关掉推理
    assert calls[1].get("reasoning_effort") == "none"


def test_deep_thinking_doubles_the_token_budget(monkeypatch):
    """深度思考时，token 预算必须同时装下"推理 + 正文"。

    实测带人设的推理模型，光推理就能写 3000~6800 字（≈1000~1700 token）；
    预算只有 2048 时正文会被截成空串。所以设置里的数值当作"正文预算"，
    推理再拿一份。
    """
    seen: list[int] = []

    def fake_stream_chat(request, options, on_chunk, cancel_check=None, **_kw):
        seen.append(request.max_tokens)
        on_chunk(FULL_TEXT)
        return FULL_TEXT

    monkeypatch.setattr(
        "nexus_ai.services.chat.service.stream_chat", fake_stream_chat
    )
    svc = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(
            base_url="https://api.example.com/v1",
            api_key="k",
            model_id="m",
            max_tokens=2048,
            deep_thinking=True,
        ),
    )
    finished = threading.Event()
    svc.send_message(
        "c1", [], "hi",
        on_chunk=lambda _d: None,
        on_finished=lambda m: finished.set(),
        on_error=lambda e: None,
    )
    assert _wait(finished)
    assert seen and seen[0] >= 4096, f"深度思考的预算没翻倍：{seen}"


def test_resolver_switches_reach_the_request(monkeypatch):
    """回归：设置里的「联网搜索 / 深度思考」必须真的进请求。

    曾经 `_run_generation` 从 resolver 合并默认参数时只拷了
    base_url / model / temperature / max_tokens，开关悄悄丢掉——
    设置打开了、请求里永远是 False（表现就是"开了没反应"）。
    """
    seen_stream: list[dict] = []
    seen_thinking: list[bool] = []
    seen_tools: list[list[str]] = []
    rounds = {"n": 0}

    def fake_complete(request, options):
        rounds["n"] += 1
        seen_tools.append([t["function"]["name"] for t in (request.tools or [])])
        if rounds["n"] > 1:  # 第一轮要搜，第二轮拿到结果后收手
            return {
                "choices": [
                    {"message": {"content": "说完了"}, "finish_reason": "stop"}
                ]
            }
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {
                                    "name": "web_search",
                                    "arguments": "{\"query\": \"上海天气\"}",
                                },
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        }

    def fake_stream(request, options, on_chunk, cancel_check=None, **kw):
        seen_stream.append({
            "deep": request.deep_thinking,
            "effort": request.thinking_effort,
            "tool_context": any(
                "联网" in str(m.get("content")) for m in request.messages
            ),
        })
        seen_thinking.append("on_thinking" in kw)
        on_chunk("好的")
        return "好的"

    monkeypatch.setattr(
        "nexus_ai.services.chat.service.complete_chat", fake_complete
    )
    monkeypatch.setattr(
        "nexus_ai.services.chat.service.stream_chat", fake_stream
    )

    class _Search:
        def __init__(self):
            self.queries = []

        def search_safe(self, query, limit=5):
            self.queries.append(query)
            return ([{"title": "t", "url": "u", "snippet": "s"}], "")

        def format_for_prompt(self, results):
            return "【联网搜索】上海今天小雨"

    search = _Search()
    svc = ChatServiceImpl(
        InMemoryChatRepository(),
        defaults=ChatRequestDefaults(),
    )
    svc.attach_search_service(search)
    svc.attach_defaults_resolver(
        lambda _cid: ChatRequestDefaults(
            base_url="https://api.example.com/v1",
            api_key="k",
            model_id="m",
            web_search=True,
            deep_thinking=True,
            thinking_effort="high",
        )
    )

    finished = threading.Event()
    errors: list[str] = []
    svc.send_message(
        "c1",
        [],
        "帮我查天气",
        on_chunk=lambda _d: None,
        on_thinking=lambda _d: None,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    assert _wait(finished), "生成未结束"
    assert not errors, errors

    assert seen_tools and set(seen_tools[0]) == {"web_search", "web_fetch"}, (
        "没把联网工具带上"
    )
    assert search.queries == ["上海天气"], "模型要搜但没执行搜索"
    assert seen_stream[0]["deep"] is True, "深度思考开关没进请求"
    assert seen_stream[0]["effort"] == "high"
    assert seen_thinking[0] is True, "开启思考时没把 on_thinking 传给客户端"
    assert seen_stream[0]["tool_context"] is True, "搜索结果没注入上下文"

@pytest.mark.requires_network
def test_clear_history(sse_server):
    svc = _service(sse_server)
    finished = threading.Event()
    svc.send_message(
        "c1", [], "normal",
        on_chunk=lambda _d: None,
        on_finished=lambda m: finished.set(),
        on_error=lambda e: None,
    )
    assert _wait(finished)
    assert svc.get_history("c1")
    svc.clear_history("c1")
    assert svc.get_history("c1") == []
