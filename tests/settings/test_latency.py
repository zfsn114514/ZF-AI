"""性能验收：settings.json 读写延迟 < 5ms（内存缓存 + 异步落盘）。"""
from __future__ import annotations

import time

N = 500
BUDGET_MS = 5.0


class TestLatency:
    def test_get_latency_under_budget(self, service):
        service.get("chat.temperature")  # 预热
        start = time.perf_counter()
        for _ in range(N):
            service.get("chat.temperature")
        elapsed_ms = (time.perf_counter() - start) / N * 1000
        assert elapsed_ms < BUDGET_MS, f"get 平均延迟 {elapsed_ms:.3f}ms 超预算"

    def test_set_latency_under_budget(self, service):
        """set 只写内存并触发后台防抖落盘，不应被磁盘 I/O 阻塞。"""
        service.set("chat.temperature", 0.7)  # 预热
        start = time.perf_counter()
        for i in range(N):
            service.set("chat.temperature", 0.5 + (i % 10) / 20)
        elapsed_ms = (time.perf_counter() - start) / N * 1000
        assert elapsed_ms < BUDGET_MS, f"set 平均延迟 {elapsed_ms:.3f}ms 超预算"
        service.flush()

    def test_flush_once_is_reasonably_fast(self, service):
        """单次落盘为小文件原子写，允许超过 5ms 但必须远小于 1s。"""
        start = time.perf_counter()
        service.flush()
        assert (time.perf_counter() - start) < 1.0
