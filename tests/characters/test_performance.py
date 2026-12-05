"""性能基准（验收标准 3：1000 个角色的 list_characters < 100ms）。"""
from __future__ import annotations

import time

import pytest

from nexus_ai.core.models import Character
from nexus_ai.services.characters import CharacterServiceImpl

pytestmark = pytest.mark.perf


def _make_service_with(n: int, repo) -> CharacterServiceImpl:
    svc = CharacterServiceImpl(repo)
    for i in range(n):
        svc.save_character(
            Character(
                id=f"perf-{i:04d}",
                name=f"角色{i}",
                persona="性能测试用角色设定，长度中等，模拟真实数据。" * 3,
                greeting="你好！",
                tags=["性能", "测试", f"组{i % 10}"],
            )
        )
    svc.flush()
    return svc


class TestPerformance:
    def test_list_1000_characters_under_100ms(self, repo):
        svc = _make_service_with(1000, repo)
        try:
            assert len(svc.list_characters()) == 1000
            # 预热一次，排除首帧解释器抖动后测多次取最大值
            svc.list_characters()
            worst = 0.0
            for _ in range(10):
                started = time.perf_counter()
                result = svc.list_characters()
                worst = max(worst, (time.perf_counter() - started) * 1000)
                assert len(result) == 1000
            assert worst < 100.0, f"list_characters 最差耗时 {worst:.2f}ms 超过 100ms"
        finally:
            svc.close()

    def test_single_operations_under_50ms(self, repo):
        """铁律：单次方法调用不得阻塞超过 50ms（1000 角色规模下）。"""
        svc = _make_service_with(1000, repo)
        try:
            started = time.perf_counter()
            svc.get_character("perf-0500")
            assert (time.perf_counter() - started) * 1000 < 50.0

            started = time.perf_counter()
            saved = svc.save_character(Character(id="", name="即时保存"))
            assert (time.perf_counter() - started) * 1000 < 50.0

            started = time.perf_counter()
            svc.delete_character(saved.id)
            assert (time.perf_counter() - started) * 1000 < 50.0
        finally:
            svc.close()
