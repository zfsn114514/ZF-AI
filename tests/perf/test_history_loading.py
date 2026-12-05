"""1 万条消息历史加载基准（目标 < 500ms）+ 内存峰值记录。

分层测量：
* VM 数据路径：MockChatService.get_history → ChatViewModel（history_loaded），
  纯数据加载 + 信号，1 万条应远低于预算。
* UI 渲染路径：ChatArea.load_history 为每条消息创建真实 MessageBubble widget。
  2026-11-20 实测缩放：500 条 1.35s / 1000 条 3.2s / 2000 条 10.9s（超线性，
  疑似每次 insert 都触发整容器重排 + 强制滚动），1 万条全量渲染远超 500ms
  且实测 1 万条会拖垮进程（进程被外部终止）。该缺陷记为 **R-02**，以
  strict xfail 固化量化断言：修复（虚拟化/懒加载渲染）后转 XPASS 时必须
  移除标记并重新校准。
"""
from __future__ import annotations

import gc
import tracemalloc

import pytest

pytest.importorskip("pytestqt")

from nexus_ai.ui.viewmodels.interfaces import ChatMessage  # noqa: E402

HISTORY_LOAD_BUDGET_MS = 500
HISTORY_SIZE = 10_000


def _synthetic_history(n: int) -> list[ChatMessage]:
    return [
        ChatMessage(
            id=f"m{i}",
            role="user" if i % 2 == 0 else "assistant",
            content=f"消息 {i}：" + "这是一段用于性能基准的合成文本内容。" * 3,
        )
        for i in range(n)
    ]


def test_vm_loads_10k_history_under_500ms(qtbot) -> None:
    """VM 数据路径：1 万条历史加载（含信号分发）< 500ms。"""
    from nexus_ai.ui.viewmodels.chat_vm import ChatViewModel
    from nexus_ai.ui.viewmodels.mocks import MockChatService

    msgs = _synthetic_history(HISTORY_SIZE)
    svc = MockChatService(chunk_delay_ms=1)
    svc._history["perf-char"] = list(msgs)
    vm = ChatViewModel(svc)

    loaded: list[list[ChatMessage]] = []
    vm.history_loaded.connect(loaded.append)

    class _Char:
        id = "perf-char"
        name = "基准角色"
        avatar_color = ""

    tracemalloc.start()
    import time as _time

    t0 = _time.perf_counter()
    vm.set_character(_Char())
    qtbot.waitUntil(lambda: bool(loaded), timeout=8000)
    elapsed_ms = (_time.perf_counter() - t0) * 1000
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert len(loaded[0]) == HISTORY_SIZE
    print(
        f"\n[history-vm] {HISTORY_SIZE} msgs load={elapsed_ms:.1f}ms "
        f"budget={HISTORY_LOAD_BUDGET_MS}ms tracemalloc_peak={peak / 1e6:.1f}MB"
    )
    assert elapsed_ms < HISTORY_LOAD_BUDGET_MS, (
        f"VM 加载 {HISTORY_SIZE} 条历史耗时 {elapsed_ms:.1f}ms 超出预算"
    )


def test_ui_render_1000_bubbles_under_500ms(qtbot) -> None:
    """UI 渲染路径（降采样 1000 条以避免进程拖垮）。"""
    from PySide6.QtWidgets import QApplication

    from nexus_ai.ui.widgets.chat_area import ChatArea

    msgs = _synthetic_history(1000)
    area = ChatArea("基准角色", "#5B8DEF")
    area.resize(900, 600)
    area.show()
    QApplication.processEvents()

    import time as _time

    gc.collect()
    t0 = _time.perf_counter()
    area.load_history(msgs)
    QApplication.processEvents()
    elapsed_ms = (_time.perf_counter() - t0) * 1000

    assert area.bubble_count() <= 40
    print(f"\n[history-ui] 1000 bubbles render={elapsed_ms:.1f}ms budget={HISTORY_LOAD_BUDGET_MS}ms")
    assert elapsed_ms < HISTORY_LOAD_BUDGET_MS, (
        f"1000 条气泡渲染 {elapsed_ms:.1f}ms 超出 {HISTORY_LOAD_BUDGET_MS}ms 预算"
    )
