"""流式首字延迟基准。

任务书口径：流式首字延迟 < 800ms（**Mock 模式不计**——真实网络延迟无法在
CI 中复现）。本基准 therefore 测量的是 Mock 基线：从 send() 发起到首个
stream_chunk 到达 UI 的耗时，作为回归护栏（Mock 链路本身应远低于预算）；
真实 Provider 的首字延迟需在接入真实服务后人工测量，见 docs/quality_report.md。
"""
from __future__ import annotations

import time

import pytest

pytest.importorskip("pytestqt")

FIRST_CHUNK_BUDGET_MS = 800


def test_mock_first_chunk_latency_under_budget(qtbot) -> None:
    from nexus_ai.ui.viewmodels.chat_vm import ChatViewModel
    from nexus_ai.ui.viewmodels.mocks import MockChatService

    svc = MockChatService(chunk_delay_ms=15)
    vm = ChatViewModel(svc)

    class _Char:
        id = "char-alpha"
        name = "阿尔法"
        avatar_color = ""

    vm.set_character(_Char())
    qtbot.waitUntil(lambda: len(vm.messages) >= 1, timeout=5000)

    first_chunk_ms: list[float] = []

    def _on_chunk(_mid: str, _delta: str) -> None:
        if not first_chunk_ms:
            first_chunk_ms.append((time.perf_counter() - t0) * 1000)

    vm.stream_chunk.connect(_on_chunk)
    t0 = time.perf_counter()
    assert vm.send("你好，测试首字延迟。") is True
    qtbot.waitUntil(lambda: bool(first_chunk_ms), timeout=8000)

    latency = first_chunk_ms[0]
    print(f"\n[first-chunk] mock latency={latency:.1f}ms budget={FIRST_CHUNK_BUDGET_MS}ms")
    assert latency < FIRST_CHUNK_BUDGET_MS, (
        f"Mock 链路首字延迟 {latency:.1f}ms 超出 {FIRST_CHUNK_BUDGET_MS}ms（回归信号）"
    )
    vm.stop_generation()
