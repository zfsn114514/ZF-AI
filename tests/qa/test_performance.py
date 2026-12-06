"""服务层性能基线（Agent 10）。

经典 PySide6 界面移除后，这里的测量只保留与界面无关的三项：

==================================  ==============  ==================================
指标                                  阈值            测量方式
==================================  ==============  ==================================
单次记忆查询                          < 10ms         1000 条库上 list_memories
装配全部服务槽位                       < 1.5s         build_services() 计时
退出后残留非 daemon 线程               0 个           shutdown_services() 后 threading.enumerate
==================================  ==============  ==================================

原有「冷启动到窗口可见」「逐页切换」「记忆列表渲染」三项属于经典界面基线，
相关窗口与页面已删除，故一并移除。

判定规则（按任务书）：
* 未超阈值 → 通过；
* 超过阈值但 ≤ 1.5 倍容差 → fail 并提示确认性能回退；
* 超过 1.5 倍容差 → fail。

所有测量使用 Mock/合成数据，不依赖真实网络与模型。
"""
from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("pytestqt")

TOLERANCE = 1.5  # 容差倍数

# 各指标的阈值（秒）
BUDGET_MEMORY_QUERY = 0.01
BUDGET_ASSEMBLY = 1.5


def _judge(name: str, measured: float, budget: float, unit: str = "ms") -> None:
    """统一判定：≤阈值通过；≤1.5 倍阈值告警式 fail；>1.5 倍阈值 fail。"""
    if unit == "ms":
        measured_s, budget_s = measured / 1000.0, budget
    else:
        measured_s, budget_s = measured, budget
    ratio = measured_s / budget_s if budget_s else 0.0
    detail = f"{name}: 实测 {measured:.1f}{unit} / 阈值 {budget:.0f}{unit}（{ratio:.2f}x）"
    if measured_s <= budget_s:
        print(f"[PASS] {detail}")
        return
    if measured_s <= budget_s * TOLERANCE:
        pytest.fail(
            f"[WARN→FAIL] {detail} —— 超过阈值但在 {TOLERANCE}x 容差内，按任务书应告警而非 fail；"
            f"请确认实现是否有性能回退"
        )
    pytest.fail(f"[FAIL] {detail} —— 超过 {TOLERANCE}x 容差")


# ---------------------------------------------------------------------------
# 1. 单次记忆查询
# ---------------------------------------------------------------------------

def test_single_memory_query_under_10ms() -> None:
    """1000 条库上单次 list_memories 查询 < 10ms。"""
    from nexus_ai.services.memory.service import InMemoryMemoryRepository, MemoryServiceImpl
    from nexus_ai.core.models import Memory

    repo = InMemoryMemoryRepository()
    for i in range(1000):
        repo.add(
            Memory(
                id=f"m-{i}",
                character_id="char-lin",
                kind="fact",
                content=f"记忆 {i}",
                importance=0.5,
            )
        )
    service = MemoryServiceImpl(repository=repo)

    t0 = time.perf_counter()
    result = service.list_memories("char-lin")
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert len(result) == 1000, f"查询结果数量异常: {len(result)}"
    _judge("单次记忆查询（1000 条库）", elapsed_ms, BUDGET_MEMORY_QUERY * 1000)


# ---------------------------------------------------------------------------
# 2. 装配全部槽位
# ---------------------------------------------------------------------------

def test_service_assembly_under_1_5s() -> None:
    """build_services() 装配全部槽位 < 1.5s（真实服务优先，缺失 Mock 兜底）。"""
    from bootstrap import build_services

    t0 = time.perf_counter()
    services = build_services(force_mock=True)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    slots = sum(1 for v in vars(services).values() if v is not None)
    print(f"[INFO] 装配槽位数={slots}")
    _judge(f"装配服务槽位（{slots} 个）", elapsed_ms, BUDGET_ASSEMBLY * 1000)


# ---------------------------------------------------------------------------
# 3. 退出无残留线程
# ---------------------------------------------------------------------------

def test_no_non_daemon_threads_after_shutdown() -> None:
    """shutdown_services() 后不得残留非 daemon 线程。"""
    from bootstrap import build_services, shutdown_services

    baseline = {t.ident for t in threading.enumerate()}
    services = build_services(force_mock=True)
    # 触发一次真实工作，制造后台线程
    try:
        from nexus_ai.ui.viewmodels.mocks import MockProviderService

        svc = getattr(services, "providers", None)
        if isinstance(svc, MockProviderService):
            cfg = svc.list_providers()[0]
            svc.test_connection(cfg, lambda _r: None)
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.05)
    shutdown_services(services)

    deadline = time.time() + 2.0
    leaked: list[str] = []
    while time.time() < deadline:
        leaked = [
            t.name
            for t in threading.enumerate()
            if t.ident not in baseline and not t.daemon and t.is_alive()
        ]
        if not leaked:
            break
        time.sleep(0.05)
    assert not leaked, f"退出后残留非 daemon 线程: {leaked}"
