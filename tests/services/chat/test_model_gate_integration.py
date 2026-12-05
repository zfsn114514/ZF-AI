"""模型占用闸门在真实调用链上的效果。

要证明的是：**聊天窗口**与**实时语音会话**（两者共用同一个 ``ChatService``
→ 同一条 HTTP 客户端链路）同时发消息时，本地模型同一时刻只跑一个。

做法：让假服务器在处理请求期间"卡住"，两个客户端线程并发请求，
断言服务器观测到的**并发峰值 == 1**。
"""
from __future__ import annotations

import threading
import time

from nexus_ai.services.chat.client import StreamOptions, StreamRequest, stream_chat

from fake_server import EXPECTED_API_KEY


def _request(server) -> StreamRequest:
    return StreamRequest(
        base_url=server.base_url,
        api_key=EXPECTED_API_KEY,
        model_id="test-model",
        messages=[{"role": "user", "content": "stall"}],
        max_tokens=256,
    )


def test_local_model_is_serialized(sse_server):
    """两个并发请求打同一个本地模型 → 服务器观测到的并发峰值必须是 1。"""
    options = StreamOptions()
    results: list[str] = []
    errors: list[str] = []

    def worker() -> None:
        try:
            results.append(stream_chat(_request(sse_server), options, lambda _d: None))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not errors, errors
    assert len(results) == 2
    assert sse_server.state.max_active == 1, (
        f"本地模型没有互斥，服务器观测到并发峰值 {sse_server.state.max_active}"
    )


def test_gate_is_released_after_failure(sse_server):
    """请求失败后闸门必须释放，否则后续请求会一直排队。"""
    from nexus_ai.services.providers.resource import global_model_gate

    options = StreamOptions()
    request = StreamRequest(
        base_url=sse_server.base_url,
        api_key=EXPECTED_API_KEY,
        model_id="test-model",
        messages=[{"role": "user", "content": "error"}],
        max_tokens=256,
    )
    try:
        stream_chat(request, options, lambda _d: None)
    except Exception:  # noqa: BLE001 - 场景本身就会失败
        pass
    # 闸门已释放 → 再拿一次应当立刻成功（不排队）
    started = time.monotonic()
    lease = global_model_gate().acquire(sse_server.base_url, "test-model", timeout=2.0)
    assert lease is not None
    assert time.monotonic() - started < 1.0
    global_model_gate().release(lease)
