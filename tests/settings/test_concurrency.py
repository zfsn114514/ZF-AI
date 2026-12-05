"""并发安全测试：多线程 set 不损坏文件、最终一致性。"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from nexus_ai.services.settings import JsonFileBackend, SettingsServiceImpl

THREADS = 8
WRITES_PER_THREAD = 50


class TestConcurrentSet:
    def test_concurrent_sets_produce_valid_file(self, data_dir):
        path = Path(data_dir) / "settings.json"
        svc = SettingsServiceImpl(JsonFileBackend(path))
        errors: list[Exception] = []

        def worker(tid: int) -> None:
            try:
                for i in range(WRITES_PER_THREAD):
                    svc.set("chat.max_tokens", 1000 + tid * WRITES_PER_THREAD + i)
                    svc.set("chat.temperature", round(0.1 + (i % 19) / 10, 1))
                    svc.set("memory.inject_max_items", i % 31)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(THREADS)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        svc.flush()
        svc.close()
        assert not errors

        # 文件必须是合法 JSON 且键值齐全
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert "chat.max_tokens" in data
        assert 1000 <= data["chat.max_tokens"] <= 1000 + THREADS * WRITES_PER_THREAD
        assert 0.0 <= data["chat.temperature"] <= 2.0
        assert 0 <= data["memory.inject_max_items"] <= 30

        # 重启后可读回，值一致
        revived = SettingsServiceImpl(JsonFileBackend(path))
        try:
            assert revived.get("chat.max_tokens") == data["chat.max_tokens"]
            assert revived.get("chat.temperature") == pytest.approx(
                data["chat.temperature"],
            )
        finally:
            revived.close()

    def test_concurrent_mixed_keys_no_loss(self, data_dir):
        path = Path(data_dir) / "settings.json"
        svc = SettingsServiceImpl(JsonFileBackend(path))

        def worker(tid: int) -> None:
            for i in range(WRITES_PER_THREAD):
                svc.set(f"agent{tid}.counter.{i % 5}", i)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        svc.flush()
        svc.close()

        revived = SettingsServiceImpl(JsonFileBackend(path))
        try:
            # 每个线程的 5 个计数键都应存在（最后写入的值保留）
            for tid in range(4):
                for slot in range(5):
                    assert revived.get(f"agent{tid}.counter.{slot}") is not None
        finally:
            revived.close()
