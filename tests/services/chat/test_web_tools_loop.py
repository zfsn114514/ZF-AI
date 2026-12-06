"""联网工具循环：搜索 → 打开网页 → 带着正文作答。"""
from __future__ import annotations

import threading

from nexus_ai.core.models import ChatMessage
from nexus_ai.services.chat.repository import InMemoryChatRepository
from nexus_ai.services.chat.service import ChatRequestDefaults, ChatServiceImpl
from nexus_ai.services.search.backend import SearchResult
from nexus_ai.services.search.page import PageContent


def _wait(event: threading.Event, timeout: float = 5.0) -> bool:
    return event.wait(timeout)


class _FakeSearch:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.urls: list[str] = []
        self.page = PageContent(
            url="https://news.example.com/a",
            title="开封天气公告",
            text="开封今天晴，最高 12 度，西北风 3 级。",
        )

    def search_safe(self, query, limit=5):
        self.queries.append(query)
        return (
            [
                SearchResult(
                    title="开封天气公告",
                    url="https://news.example.com/a",
                    snippet="开封今天晴，最高 12 度……",
                )
            ],
            "",
        )

    def format_for_prompt(self, results):
        return "【联网搜索结果】1. 开封天气公告 https://news.example.com/a 摘要：开封今天晴"

    def fetch_safe(self, url, max_chars=4000):
        self.urls.append(url)
        if url.endswith("/broken"):
            return (None, "网页返回 HTTP 404")
        return (self.page, "")

    def format_page_for_prompt(self, page):
        return f"【网页正文】{page.title}\n来源：{page.url}\n{page.text}"


def _run(
    monkeypatch,
    script,
    search,
    *,
    text: str = "开封今天天气怎么样？",
    auto_fetch=None,
    web_search: bool = True,
):
    """按 ``script`` 依次返回每轮 complete_chat 的结果。"""
    calls = {"n": 0}
    seen_messages: list[list[dict]] = []

    def fake_complete(request, options):
        seen_messages.append(list(request.messages))
        index = min(calls["n"], len(script) - 1)
        calls["n"] += 1
        return script[index]

    streamed: dict[str, object] = {}

    def fake_stream(request, options, on_chunk, cancel_check=None, **kw):
        streamed["messages"] = list(request.messages)
        on_chunk("开封今天晴，12 度。")
        return "开封今天晴，12 度。"

    monkeypatch.setattr(
        "nexus_ai.services.chat.service.complete_chat", fake_complete
    )
    monkeypatch.setattr(
        "nexus_ai.services.chat.service.stream_chat", fake_stream
    )

    svc = ChatServiceImpl(InMemoryChatRepository(), defaults=ChatRequestDefaults())
    svc.attach_search_service(search)
    overrides = {"web_search": web_search}
    if auto_fetch is not None:
        overrides["web_auto_fetch"] = auto_fetch
    svc.attach_defaults_resolver(
        lambda _cid: ChatRequestDefaults(
            base_url="https://api.example.com/v1",
            api_key="k",
            model_id="m",
            **overrides,
        )
    )

    finished = threading.Event()
    errors: list[str] = []
    svc.send_message(
        "c1",
        [],
        text,
        on_chunk=lambda _d: None,
        on_finished=lambda m: finished.set(),
        on_error=errors.append,
    )
    assert _wait(finished), "生成未结束"
    assert not errors, errors
    return seen_messages, streamed["messages"]


def _tool_round(name: str, arguments: str) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call-{name}",
                            "type": "function",
                            "function": {"name": name, "arguments": arguments},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ]
    }


_STOP = {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}


def test_search_then_fetch_chain(monkeypatch):
    search = _FakeSearch()
    seen, streamed = _run(
        monkeypatch,
        [
            _tool_round("web_search", '{"query": "开封 今天 天气"}'),
            _tool_round("web_fetch", '{"url": "https://news.example.com/a"}'),
            _STOP,
        ],
        search,
    )

    assert search.queries == ["开封 今天 天气"]
    assert search.urls == ["https://news.example.com/a"], "没打开搜索结果里的网页"

    # 第二轮请求里应带上一轮的搜索结果（role=tool）
    second = seen[1]
    assert any(m.get("role") == "tool" for m in second), "搜索结果没回给模型"

    # 最终作答带上了搜索摘要 + 网页正文
    joined = "\n".join(str(m.get("content")) for m in streamed)
    assert "【联网搜索结果】" in joined
    assert "【网页正文】开封天气公告" in joined
    assert "西北风 3 级" in joined


def test_fetch_failure_is_reported_to_model(monkeypatch):
    search = _FakeSearch()
    seen, streamed = _run(
        monkeypatch,
        [
            _tool_round("web_fetch", '{"url": "https://news.example.com/broken"}'),
            _STOP,
        ],
        search,
    )
    tool_message = next(m for m in seen[1] if m.get("role") == "tool")
    assert "404" in tool_message["content"]
    joined = "\n".join(str(m.get("content")) for m in streamed)
    assert "网页正文" not in joined


def test_fetch_budget_limits_pages(monkeypatch):
    search = _FakeSearch()
    script = [
        _tool_round("web_fetch", f'{{"url": "https://news.example.com/{i}"}}')
        for i in range(5)
    ] + [_STOP]
    _run(monkeypatch, script, search)
    assert len(search.urls) <= 3, "打开网页次数应有上限"


def test_tool_loop_stops_at_round_limit(monkeypatch):
    search = _FakeSearch()
    script = [_tool_round("web_search", '{"query": "循环"}')] * 6
    seen, streamed = _run(monkeypatch, script, search)
    assert len(seen) <= 3, "工具轮数应有上限"
    assert any("联网搜索" in str(m.get("content")) for m in streamed)


def test_no_search_when_tool_not_requested(monkeypatch):
    search = _FakeSearch()
    seen, _ = _run(monkeypatch, [_STOP], search, text="你好")
    assert search.queries == [] and search.urls == []
    assert len(seen) == 0, "不需要联网时不该先跑工具探测"


def test_explicit_fresh_query_falls_back_without_tool_call(monkeypatch):
    """模型带了工具却不用：明确问天气时直接兜底搜一次，不许凭记忆编。"""
    search = _FakeSearch()
    seen, streamed = _run(monkeypatch, [_STOP], search)
    assert search.queries == ["开封 天气"]
    assert search.urls == ["https://news.example.com/a"]
    joined = "\n".join(str(m.get("content")) for m in streamed)
    assert "【网页正文】开封天气公告" in joined


def test_search_off_never_searches(monkeypatch):
    """联网开关关闭时，即使问天气也不该联网。"""
    search = _FakeSearch()
    seen, _ = _run(
        monkeypatch,
        [_STOP],
        search,
        text="开封今天天气怎么样？",
        web_search=False,
    )
    assert search.queries == [] and search.urls == []
    assert len(seen) == 0


def test_sticker_never_triggers_search(monkeypatch):
    search = _FakeSearch()
    seen, _ = _run(monkeypatch, [_STOP], search, text="[发表情: 生气]")
    assert search.queries == [] and search.urls == []
    assert len(seen) == 0, "表情包不该触发任何联网探测"


def test_user_pasted_url_is_read_without_tool_call(monkeypatch):
    """用户直接贴网址：不必依赖模型工具能力，先替他打开。"""
    search = _FakeSearch()
    seen, streamed = _run(
        monkeypatch,
        [_STOP],
        search,
        text="帮我看看这个页面说了啥 https://news.example.com/a 。",
    )
    assert search.urls == ["https://news.example.com/a"], "贴了网址却没读"
    joined = "\n".join(str(m.get("content")) for m in streamed)
    assert "【网页正文】开封天气公告" in joined
    assert "西北风 3 级" in joined


def test_pasted_url_is_not_fetched_twice(monkeypatch):
    search = _FakeSearch()
    seen, streamed = _run(
        monkeypatch,
        [
            _tool_round("web_fetch", '{"url": "https://news.example.com/a"}'),
            _STOP,
        ],
        search,
        text="看看 https://news.example.com/a",
    )
    assert search.urls == ["https://news.example.com/a"], "同一网页被读了两次"
    tool_msg = next(m for m in seen[1] if m.get("role") == "tool")
    assert "已经在资料里" in tool_msg["content"]


def test_search_auto_fetches_first_result(monkeypatch):
    """小模型只搜不读时，自动打开第一条结果，回答里要有正文。"""
    search = _FakeSearch()
    seen, streamed = _run(
        monkeypatch,
        [_tool_round("web_search", '{"query": "开封 天气"}'), _STOP],
        search,
    )
    assert search.urls == ["https://news.example.com/a"], "搜完没有自动读第一条"
    joined = "\n".join(str(m.get("content")) for m in streamed)
    assert "【网页正文】开封天气公告" in joined


def test_auto_fetch_skips_blocked_result_and_tries_next(monkeypatch):
    """第一条（百度百科式）403 时，自动改读下一条而不是就此放弃。"""

    class _BlockedFirst(_FakeSearch):
        def search_safe(self, query, limit=5):
            self.queries.append(query)
            return (
                [
                    SearchResult(
                        title="开封市 百度百科",
                        url="https://baike.example.com/item/1",
                        snippet="开封，古称东京……",
                    ),
                    SearchResult(
                        title="开封天气公告",
                        url="https://news.example.com/a",
                        snippet="开封今天晴，最高 12 度……",
                    ),
                ],
                "",
            )

        def fetch_safe(self, url, max_chars=4000):
            self.urls.append(url)
            if "baike" in url:
                return (None, "该站点拒绝自动访问（HTTP 403）")
            return (self.page, "")

    search = _BlockedFirst()
    seen, streamed = _run(
        monkeypatch,
        [_tool_round("web_search", '{"query": "开封 天气"}'), _STOP],
        search,
    )
    assert search.urls == [
        "https://baike.example.com/item/1",
        "https://news.example.com/a",
    ], "第一条被拒后应该继续试第二条"
    joined = "\n".join(str(m.get("content")) for m in streamed)
    assert "【网页正文】开封天气公告" in joined


def test_auto_fetch_can_be_disabled(monkeypatch):
    search = _FakeSearch()
    seen, streamed = _run(
        monkeypatch,
        [_tool_round("web_search", '{"query": "开封 天气"}'), _STOP],
        search,
        auto_fetch=False,
    )
    assert search.urls == [], "关掉开关后不该自动读网页"
    joined = "\n".join(str(m.get("content")) for m in streamed)
    assert "【网页正文】" not in joined
    assert "【联网搜索结果】" in joined


def test_extract_urls_helper():
    from nexus_ai.services.chat.service import _extract_urls, _last_user_text

    text = "看这个 https://a.com/x?y=1，还有 http://b.cn/p 。"
    assert _extract_urls(text) == ["https://a.com/x?y=1", "http://b.cn/p"]
    assert _extract_urls("没有链接") == []
    assert _last_user_text(
        [{"role": "assistant", "content": "a"}, {"role": "user", "content": "hi"}]
    ) == "hi"
    assert _last_user_text(
        [{"role": "user", "content": [{"type": "text", "text": "看图"}]}]
    ) == "看图"
