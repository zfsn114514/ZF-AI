"""冷启动基准：从 QApplication 创建到窗口可用 < 2s。

口径（Mock 服务，GUI 线程，offscreen 渲染）：
  t0 = QApplication 创建前
  终点 = 主窗口 show() 后首个角色历史加载完成（气泡数 >= 1）
不包含 Python 解释器与 PySide6 模块导入时间（打包后的 exe 启动另有
tools/build_release.py 冒烟验证）。测量重复 3 次取中位数，可重复运行。
"""
from __future__ import annotations

import statistics
import time

import pytest

pytest.importorskip("pytestqt")

COLD_START_BUDGET_S = 2.0
RUNS = 3


def _measure_one(qtbot) -> float:
    from PySide6.QtWidgets import QApplication

    from nexus_ai.ui.app import build_mock_services
    from nexus_ai.ui.main_window import MainWindow

    t0 = time.perf_counter()
    app = QApplication.instance() or QApplication([])
    window = MainWindow(build_mock_services())
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(
        lambda: bool(window.character_vm.characters)
        and window.chat_page.chat_area.bubble_count() >= 1,
        timeout=8000,
    )
    elapsed = time.perf_counter() - t0
    app.processEvents()
    return elapsed


def test_cold_start_to_window_usable_under_2s(qtbot) -> None:
    samples = [_measure_one(qtbot) for _ in range(RUNS)]
    median = statistics.median(samples)
    print(
        f"\n[cold-start] samples={[f'{s:.3f}s' for s in samples]} median={median:.3f}s "
        f"budget={COLD_START_BUDGET_S}s"
    )
    assert median < COLD_START_BUDGET_S, (
        f"冷启动中位数 {median:.3f}s 超出 {COLD_START_BUDGET_S}s 预算（samples={samples}）"
    )
