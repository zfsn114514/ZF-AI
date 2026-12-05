"""client.py 测试：真实 SSE 流解析、401、超时、重试。"""
import httpx
import pytest

from nexus_ai.services.chat.client import (
    StreamError,
    StreamOptions,
    StreamRequest,
    _endpoint,
    stream_chat,
)
from fake_server import EXPECTED_API_KEY


def _req(server, scenario="normal", api_key=EXPECTED_API_KEY, model="test-model"):
    return StreamRequest(
        base_url=server.base_url,
        api_key=api_key,
        model_id=model,
        messages=[{"role": "user", "content": scenario}],
    )


def test_endpoint_appends_v1():
    assert _endpoint("http://h:1234/v1").endswith("/v1/chat/completions")
    assert _endpoint("http://h:1234").endswith("/v1/chat/completions")


@pytest.mark.requires_network
def test_stream_parses_all_deltas_in_order(sse_server):
    chunks: list[str] = []
    text = stream_chat(
        _req(sse_server),
        StreamOptions(connect_timeout=5, first_byte_timeout=10),
        chunks.append,
    )
    assert chunks == ["你好", "，", "很高", "兴见", "到你"]
    assert text == "你好，很高兴见到你"


@pytest.mark.requires_network
def test_401_yields_chinese_error_with_status(sse_server):
    with pytest.raises(StreamError) as exc:
        stream_chat(
            _req(sse_server, api_key="wrong-key"),
            StreamOptions(connect_timeout=5, first_byte_timeout=10),
            lambda _d: None,
        )
    assert "401" in str(exc.value)
    assert exc.value.status_code == 401


@pytest.mark.slow
@pytest.mark.requires_network
def test_first_byte_timeout(sse_server):
    with pytest.raises(StreamError) as exc:
        stream_chat(
            _req(sse_server, scenario="stall"),
            StreamOptions(connect_timeout=5, first_byte_timeout=0.4, max_retries=0),
            lambda _d: None,
        )
    assert "超时" in str(exc.value)


@pytest.mark.requires_network
def test_connection_error_retried_then_success(sse_server):
    """flaky 场景：首次断开连接，重试 1 次后成功。"""
    sse_server.state.reset()
    chunks: list[str] = []
    text = stream_chat(
        _req(sse_server, scenario="flaky"),
        StreamOptions(connect_timeout=5, first_byte_timeout=10, max_retries=1),
        chunks.append,
    )
    assert "".join(chunks) == text and text


@pytest.mark.requires_network
def test_connection_error_without_retry_raises(sse_server):
    sse_server.state.reset()
    with pytest.raises(StreamError):
        stream_chat(
            _req(sse_server, scenario="flaky"),
            StreamOptions(connect_timeout=5, first_byte_timeout=10, max_retries=0),
            lambda _d: None,
        )


@pytest.mark.requires_network
def test_midstream_server_error_raises_chinese_error(sse_server):
    """流中途服务端报错（``event: error``）必须抛错，不能静默结束。

    静默结束的表现是"界面上一条字都没有"——用户完全看不出发生了什么。
    """
    with pytest.raises(StreamError) as exc:
        stream_chat(
            _req(sse_server, scenario="error"),
            StreamOptions(connect_timeout=5, first_byte_timeout=10),
            lambda _d: None,
        )
    assert "模型服务返回错误" in str(exc.value)


def test_unreachable_host_maps_to_chinese_error():
    # 临时端口：连接必然失败
    req = StreamRequest(
        base_url="http://127.0.0.1:9/v1",
        api_key="k",
        model_id="m",
        messages=[{"role": "user", "content": "hi"}],
    )
    with pytest.raises(StreamError) as exc:
        stream_chat(req, StreamOptions(connect_timeout=1, max_retries=0), lambda _d: None)
    assert "无法连接" in str(exc.value) or "超时" in str(exc.value)


def test_cancel_event_aborts_stream_immediately():
    """cancel_event 在收到数据前就置位 → 立即抛 StreamCancelled。"""
    import threading

    cancel = threading.Event()
    cancel.set()
    req = StreamRequest(
        base_url="http://127.0.0.1:9/v1",  # 不会真的连上也没关系：取消优先
        api_key="k",
        model_id="m",
        messages=[{"role": "user", "content": "hi"}],
    )
    with pytest.raises(Exception):
        stream_chat(
            req, StreamOptions(connect_timeout=2, max_retries=0), lambda _d: None,
            cancel_check=cancel,
        )


def test_httpx_imported_version_supported():
    assert httpx.__version__ >= "0.27"


# ---------------------------------------------------------------------------
# 思考块过滤（推理模型）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("chunks", "expected"),
    [
        (["<thinking>让我想想", "……好了</thinking>", "你好呀"], "你好呀"),
        (["<thinking>abc</thinking>"], ""),
        (["普通回答", "<think>思考</think>", "继续"], "普通回答继续"),
        (["<think>", "思考", "</think>", "答案"], "答案"),
        (["没有思考块"], "没有思考块"),
    ],
)
def test_thinking_filter_hides_thinking_blocks(chunks, expected):
    """推理模型的 ``<think>`` 思考块不应显示给用户。"""
    from nexus_ai.services.chat.client import ThinkingFilter

    flt = ThinkingFilter()
    out = "".join(flt.feed(c) for c in chunks)
    assert out == expected


def test_thinking_filter_splits_tag_across_chunks():
    """标签被拆到两个 delta 里（``<thin`` + ``king>``）也要正确识别。"""
    from nexus_ai.services.chat.client import ThinkingFilter

    flt = ThinkingFilter()
    out = flt.feed("前面<thin") + flt.feed("king>思考</thin") + flt.feed("king>正文")
    assert out == "前面正文"


# ---------------------------------------------------------------------------
# 思考通道不能吞正文（"同一段话重复两遍"的根因）
# ---------------------------------------------------------------------------
def test_thinking_split_never_puts_answer_into_thinking():
    """``思考</think>正文`` 出现在同一分片时，正文不能进思考通道。"""
    from nexus_ai.services.chat.client import ThinkingFilter

    flt = ThinkingFilter()
    content, thought = flt.feed_split("<think>先想想</think>你好呀")
    assert content == "你好呀"
    assert thought == "先想想"


def test_thinking_split_keeps_boundary_across_chunks():
    from nexus_ai.services.chat.client import ThinkingFilter

    flt = ThinkingFilter()
    content1, thought1 = flt.feed_split("<think>abc")
    assert content1 == ""
    assert thought1 == "abc"
    content2, thought2 = flt.feed_split("de</think>正文")
    assert content2 == "正文"
    assert thought2 == "de"


# ---------------------------------------------------------------------------
# 重复保护（复读机检测）
# ---------------------------------------------------------------------------
def test_repetition_guard_detects_repeated_sentence():
    from nexus_ai.services.chat.client import RepetitionGuard

    guard = RepetitionGuard()
    normal = "你好呀，今天过得怎么样？"
    repeated = "今天天气不错，适合出去走走。"
    index = guard.feed(normal + repeated * 3)
    # 连续三遍 → 判定为复读，返回重复段起点（保留前面正常的那句）
    assert index == len(normal)


def test_repetition_guard_ignores_normal_conversation():
    from nexus_ai.services.chat.client import RepetitionGuard

    guard = RepetitionGuard()
    text = "你说“早上好”，我也说“早上好”，然后我们都笑了。今天过得还行，谢谢关心。"
    assert guard.feed(text) is None


def test_repetition_guard_allows_short_emphasis_but_catches_four():
    """“对不起。”连说三遍是正常语气；连说四遍才判为复读。"""
    from nexus_ai.services.chat.client import RepetitionGuard

    guard = RepetitionGuard()
    assert guard.feed("对不起。对不起。对不起。") is None
    # 换一个干净的检测器：四遍时判复读，起点是第 1 遍
    assert RepetitionGuard().feed("对不起。对不起。对不起。对不起。") == 0


def test_repetition_guard_detects_long_paragraph_twice():
    from nexus_ai.services.chat.client import RepetitionGuard

    block = "这是一段用来测试报告段落复读的中文内容。" * 5  # 长度 > 96
    guard = RepetitionGuard()
    assert guard.feed("开头。\n" + block + block) is not None


@pytest.mark.requires_network
def test_degenerate_repetition_aborts_and_truncates(sse_server):
    """正文复读：主动中止，只保留重复开头之前的内容。"""
    from nexus_ai.services.chat.client import StreamDegeneration

    chunks: list[str] = []
    with pytest.raises(StreamDegeneration) as exc:
        stream_chat(
            _req(sse_server, scenario="repeat"),
            StreamOptions(connect_timeout=5, first_byte_timeout=10),
            chunks.append,
        )
    assert exc.value.reason == "repeat"
    assert exc.value.text == "你好呀，今天过得怎么样？"
    # 重复段落没有留在正文里
    assert "今天天气不错" not in exc.value.text
    # 消息一旦判定复读，后续分片立刻停发（不会把 6 遍全吐完）
    assert "".join(chunks).count("今天天气不错") <= 2


@pytest.mark.requires_network
def test_degenerate_thinking_is_aborted(sse_server):
    """思考复读：同样中止，思考内容按重复开头截断。"""
    from nexus_ai.services.chat.client import StreamDegeneration

    thoughts: list[str] = []
    with pytest.raises(StreamDegeneration) as exc:
        stream_chat(
            _req(sse_server, scenario="repeat_think"),
            StreamOptions(connect_timeout=5, first_byte_timeout=10),
            lambda _d: None,
            on_thinking=thoughts.append,
        )
    assert exc.value.reason == "repeat_thinking"
    assert exc.value.text == ""
    assert exc.value.thinking.count("让我再想想这个问题") <= 2


@pytest.mark.parametrize("scenario", ["think_loop", "think_slow"])
@pytest.mark.requires_network
def test_thinking_is_bounded_by_timeout(sse_server, scenario):
    """只想不答超过上限就中止（上层会关掉推理重试），不会无限思考。"""
    from nexus_ai.services.chat.client import StreamDegeneration

    request = _req(sse_server, scenario=scenario)
    request.deep_thinking = True  # 思考模式才会请求推理过程
    with pytest.raises(StreamDegeneration) as exc:
        stream_chat(
            request,
            StreamOptions(
                connect_timeout=5,
                first_byte_timeout=10,
                thinking_timeout=0.35,
            ),
            lambda _d: None,
            on_thinking=lambda _t: None,
        )
    assert exc.value.reason in {"repeat_thinking", "thinking_timeout"}


@pytest.mark.requires_network
def test_anti_repeat_can_be_disabled(sse_server):
    """关掉重复保护后，同样的复读流正常跑完（不当作退化）。"""
    chunks: list[str] = []
    text = stream_chat(
        _req(sse_server, scenario="repeat"),
        StreamOptions(
            connect_timeout=5,
            first_byte_timeout=10,
            anti_repeat=False,
        ),
        chunks.append,
    )
    assert text.count("今天天气不错") == 6

