"""并发安全测试：多线程并发写不死锁；读写并行不冲突。

线程模型：每线程独立连接（见 connection.py）。写-写冲突由
busy_timeout 在锁上短暂等待解决，因此并发写既不会死锁也不会抛
"database is locked"。
"""
from __future__ import annotations

import concurrent.futures

import pytest

from nexus_ai.db import Database
from nexus_ai.db.types import Character, ChatMessage, ProviderConfig

N_THREADS = 4
N_WRITES_PER_THREAD = 40


def _create_threads(tmp_path) -> Database:
    return Database(tmp_path / "nexus.db")


def test_concurrent_writers_no_deadlock(tmp_path) -> None:
    db = _create_threads(tmp_path)
    try:
        for i in range(N_THREADS):
            db.characters.save(Character(id=f"w{i}", name=f"写入者{i}"))

        def worker(worker_index: int) -> None:
            for j in range(N_WRITES_PER_THREAD):
                db.messages.append(
                    f"w{worker_index}",
                    ChatMessage(id="", role="user", content=f"w{worker_index}-{j}"),
                )

        with concurrent.futures.ThreadPoolExecutor(max_workers=N_THREADS) as pool:
            futures = [pool.submit(worker, i) for i in range(N_THREADS)]
            # 任何线程抛错（含 database is locked）都会在这里暴露
            for future in futures:
                future.result(timeout=60)

        total = sum(db.messages.count(f"w{i}") for i in range(N_THREADS))
        assert total == N_THREADS * N_WRITES_PER_THREAD
    finally:
        db.close()


def test_read_while_write_never_blocks_out(tmp_path) -> None:
    db = _create_threads(tmp_path)
    try:
        db.characters.save(Character(id="r1", name="读者"))

        def writer() -> None:
            for j in range(100):
                db.messages.append(
                    "r1", ChatMessage(id="", role="user", content=f"c{j}")
                )

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            writer_future = pool.submit(writer)
            read_errors: list[Exception] = []

            def reader() -> None:
                try:
                    while not writer_future.done():
                        db.messages.list_by_character("r1", limit=10)
                        db.characters.get("r1")
                except Exception as exc:  # noqa: BLE001
                    read_errors.append(exc)

            pool.submit(reader).result(timeout=60)
            writer_future.result(timeout=60)
            assert read_errors == []
            assert db.messages.count("r1") == 100
    finally:
        db.close()


def test_concurrent_mixed_repositories(tmp_path) -> None:
    """设置/Provider/角色混合并发写互不干扰。"""
    db = _create_threads(tmp_path)
    try:
        def settings_worker() -> None:
            for j in range(50):
                db.settings.set(f"key-{j % 10}", j)

        def provider_worker() -> None:
            for j in range(25):
                db.providers.save(ProviderConfig(id=f"p{j}", name=f"P{j}"))

        def character_worker() -> None:
            for j in range(25):
                db.characters.save(Character(id=f"c{j}", name=f"C{j}"))

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures = [
                pool.submit(settings_worker),
                pool.submit(provider_worker),
                pool.submit(character_worker),
            ]
            for future in futures:
                future.result(timeout=60)

        assert len(db.providers.list()) == 25
        assert len(db.characters.list()) == 25
        assert db.settings.get("key-3") is not None
    finally:
        db.close()


def test_worker_exception_is_reported_not_swallowed(tmp_path) -> None:
    db = _create_threads(tmp_path)
    try:
        def bad_worker() -> None:
            db.messages.append("ghost", ChatMessage(id="", role="user", content="x"))

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            with pytest.raises(Exception):
                pool.submit(bad_worker).result(timeout=30)
    finally:
        db.close()
