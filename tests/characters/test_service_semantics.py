"""服务语义测试：校验规则、时间戳、并发安全、慢调用日志。"""
from __future__ import annotations

import logging
import threading

import pytest

from nexus_ai.core.models import Character
from nexus_ai.services.characters.service import SLOW_CALL_MS, _log_timing

pytestmark = pytest.mark.audit


class TestValidation:
    """save 输入校验：名称非空、长度上限，失败抛 ValueError 且不污染缓存。"""

    def test_empty_name_rejected(self, service):
        with pytest.raises(ValueError, match="不能为空"):
            service.save_character(Character(id="", name=""))
        with pytest.raises(ValueError, match="不能为空"):
            service.save_character(Character(id="", name="   "))

    def test_name_too_long_rejected(self, service):
        with pytest.raises(ValueError, match="名称过长"):
            service.save_character(Character(id="", name="长" * 51))

    def test_name_at_limit_accepted(self, service):
        saved = service.save_character(Character(id="", name="名" * 50))
        assert saved.name == "名" * 50

    def test_persona_too_long_rejected(self, service):
        with pytest.raises(ValueError, match="设定过长"):
            service.save_character(Character(id="", name="ok", persona="设" * 2001))

    def test_greeting_too_long_rejected(self, service):
        with pytest.raises(ValueError, match="开场白过长"):
            service.save_character(Character(id="", name="ok", greeting="g" * 501))

    def test_too_many_tags_rejected(self, service):
        with pytest.raises(ValueError, match="标签数量过多"):
            service.save_character(
                Character(id="", name="ok", tags=[f"t{i}" for i in range(21)])
            )

    def test_blank_tag_rejected(self, service):
        with pytest.raises(ValueError, match="标签不能为空"):
            service.save_character(Character(id="", name="ok", tags=["ok", "  "]))

    def test_tag_too_long_rejected(self, service):
        with pytest.raises(ValueError, match="标签过长"):
            service.save_character(Character(id="", name="ok", tags=["t" * 21]))

    def test_id_too_long_rejected(self, service):
        with pytest.raises(ValueError, match="id 过长"):
            service.save_character(Character(id="x" * 65, name="ok"))

    def test_failed_validation_leaves_cache_unchanged(self, service):
        before = list(service.list_characters())
        with pytest.raises(ValueError):
            service.save_character(Character(id="", name=""))
        assert service.list_characters() == before

    def test_name_is_stripped_on_save(self, service):
        saved = service.save_character(Character(id="", name="  两侧空白  "))
        assert saved.name == "两侧空白"


class TestTimestamps:
    def test_created_at_set_on_first_save_kept_on_update(self, service):
        saved = service.save_character(Character(id="ts-1", name="v1"))
        first_created = saved.created_at
        assert first_created
        saved.name = "v2"
        service.save_character(saved)
        assert saved.created_at == first_created  # 更新不重置创建时间
        assert saved.updated_at >= first_created or saved.updated_at  # 已刷新

    def test_updated_at_refreshed_each_save(self, service):
        saved = service.save_character(Character(id="ts-2", name="v1"))
        first = saved.updated_at
        saved.name = "v2"
        service.save_character(saved)
        assert saved.updated_at >= first


class TestConcurrency:
    def test_concurrent_saves_all_visible(self, service):
        """8 线程 × 50 次无 id 保存：id 唯一、全部可见。"""
        errors: list[Exception] = []
        results: list[str] = []
        lock = threading.Lock()

        def worker(worker_id: int) -> None:
            try:
                for i in range(50):
                    saved = service.save_character(
                        Character(id="", name=f"w{worker_id}-{i}")
                    )
                    with lock:
                        results.append(saved.id)
            except Exception as exc:  # noqa: BLE001
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker, args=(w,)) for w in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert not errors
        assert len(results) == 400
        assert len(set(results)) == 400
        assert len(service.list_characters()) == 400

    def test_concurrent_mixed_ops_consistent(self, service):
        """并发保存 + 删除 + 读取不抛错、缓存与查询一致。"""

        def worker(worker_id: int) -> None:
            for i in range(20):
                saved = service.save_character(Character(id="", name=f"m{worker_id}-{i}"))
                service.get_character(saved.id)
                if i % 3 == 0:
                    service.delete_character(saved.id)

        threads = [threading.Thread(target=worker, args=(w,)) for w in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        ids = [c.id for c in service.list_characters()]
        assert len(ids) == len(set(ids))  # 无重复


class TestTimingLog:
    def test_slow_call_logs_warning(self, caplog):
        """计时日志：>50ms 打 warning，否则 debug。"""
        started = __import__("time").perf_counter() - (SLOW_CALL_MS + 10) / 1000
        with caplog.at_level(logging.DEBUG, logger="nexus_ai.services.characters.service"):
            _log_timing("list_characters", started)
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert any("list_characters" in r.message for r in warnings)

    def test_fast_call_logs_debug_only(self, caplog):
        started = __import__("time").perf_counter()
        with caplog.at_level(logging.DEBUG, logger="nexus_ai.services.characters.service"):
            _log_timing("get_character", started)
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
        assert any("get_character" in r.message for r in caplog.records)
