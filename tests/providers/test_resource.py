"""ModelResourceManager 测试：租约、并发限额、优先级排队、卸载四态。

异步测试统一用 ``asyncio.run`` 驱动，避免依赖 pytest-asyncio 的模式配置。
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from nexus_ai.services.providers.resource import (
    ModelResourceManager,
    ProviderCapabilities,
    ResourceBusyError,
)

from .conftest import make_provider


def run(coro):
    """在独立事件循环里跑协程。"""
    return asyncio.run(coro)


def local_manager(**kwargs) -> ModelResourceManager:
    """本地 Provider（并发上限 1）。"""
    caps = {"p-local": ProviderCapabilities(kind="local", max_concurrency=1)}
    caps.update(kwargs.pop("capabilities", {}))
    return ModelResourceManager(capabilities=caps, **kwargs)


# ---------------------------------------------------------------------------
# 租约
# ---------------------------------------------------------------------------

def test_acquire_returns_lease():
    async def scenario():
        manager = local_manager()
        lease = await manager.acquire("p-local", "m1")
        assert lease.provider_id == "p-local"
        assert lease.model_id == "m1"
        assert lease.lease_id
        await manager.release(lease)

    run(scenario())


def test_same_model_shares_leases():
    """同一 (provider, model) 可被多个租约共享。"""
    async def scenario():
        manager = ModelResourceManager(
            capabilities={"p-cloud": ProviderCapabilities("cloud", 4)}
        )
        first = await manager.acquire("p-cloud", "m1")
        second = await manager.acquire("p-cloud", "m1")
        assert first.lease_id != second.lease_id
        status = manager.status()
        assert status["providers"]["p-cloud"]["active_leases"] == 2
        assert status["providers"]["p-cloud"]["models"] == ["m1"]
        await manager.release(first)
        await manager.release(second)

    run(scenario())


def test_release_unknown_lease_is_idempotent():
    async def scenario():
        manager = local_manager()
        from nexus_ai.services.providers.resource import Lease

        outcome = await manager.release(Lease("p-local", "m1", "ghost"))
        assert outcome == "skipped"

    run(scenario())


# ---------------------------------------------------------------------------
# 并发限额与排队
# ---------------------------------------------------------------------------

def test_local_provider_limit_is_one():
    """本地 Provider 并发上限为 1，第二个请求排队而非报错。"""
    async def scenario():
        manager = local_manager()
        lease = await manager.acquire("p-local", "m1")

        waiter = asyncio.create_task(manager.acquire("p-local", "m1", timeout=5))
        await asyncio.sleep(0.05)
        assert not waiter.done()  # 排队中，不抛错

        status = manager.status()
        assert status["providers"]["p-local"]["queued"] == 1
        assert status["providers"]["p-local"]["active_leases"] == 1

        await manager.release(lease)
        second = await asyncio.wait_for(waiter, timeout=2)
        assert second.lease_id
        await manager.release(second)

    run(scenario())


def test_cloud_default_limit_is_four():
    async def scenario():
        manager = ModelResourceManager()
        leases = [await manager.acquire("p-cloud", f"m{i}") for i in range(4)]
        assert manager.status()["providers"]["p-cloud"]["active_leases"] == 4

        waiter = asyncio.create_task(manager.acquire("p-cloud", "m5", timeout=5))
        await asyncio.sleep(0.05)
        assert not waiter.done()
        for lease in leases:
            await manager.release(lease)
        fifth = await asyncio.wait_for(waiter, timeout=2)
        await manager.release(fifth)

    run(scenario())


def test_queue_timeout_raises_resource_busy():
    async def scenario():
        manager = local_manager()
        lease = await manager.acquire("p-local", "m1")
        with pytest.raises(ResourceBusyError) as excinfo:
            await manager.acquire("p-local", "m1", timeout=0.2)
        assert excinfo.value.provider_id == "p-local"
        await manager.release(lease)

    run(scenario())


def test_priority_ordering_high_first():
    """高优先级请求先拿到释放出来的名额。"""
    async def scenario():
        manager = local_manager()
        lease = await manager.acquire("p-local", "m1")

        low = asyncio.create_task(manager.acquire("p-local", "m1", priority="low", timeout=5))
        await asyncio.sleep(0.02)
        high = asyncio.create_task(
            manager.acquire("p-local", "m1", priority="high", timeout=5)
        )
        await asyncio.sleep(0.02)
        assert manager.status()["providers"]["p-local"]["queued"] == 2

        await manager.release(lease)
        winner = await asyncio.wait_for(high, timeout=2)
        assert not low.done()  # 低优先级仍在排队

        await manager.release(winner)
        loser = await asyncio.wait_for(low, timeout=2)
        await manager.release(loser)

    run(scenario())


def test_concurrency_override_is_configurable():
    async def scenario():
        manager = ModelResourceManager(concurrency={"p-local": 3})
        leases = [await manager.acquire("p-local", f"m{i}") for i in range(3)]
        assert manager.status()["providers"]["p-local"]["max_concurrency"] == 3
        for lease in leases:
            await manager.release(lease)

    run(scenario())


def test_local_provider_detected_from_provider_type():
    """本地 Provider 类型自动推导为并发 1。"""
    from nexus_ai.services.providers.repository import InMemoryProviderRepository

    repo = InMemoryProviderRepository([make_provider("p1", provider_type="ollama")])
    manager = ModelResourceManager(repo)

    async def scenario():
        lease = await manager.acquire("p1", "m1")
        assert manager.status()["providers"]["p1"]["max_concurrency"] == 1
        assert manager.status()["providers"]["p1"]["kind"] == "local"
        await manager.release(lease)

    run(scenario())


# ---------------------------------------------------------------------------
# 卸载四态
# ---------------------------------------------------------------------------

def test_unload_skipped_when_forced_unload_unsupported():
    """不支持强制卸载时连尝试都不做（ADR-07）。"""
    calls: list[tuple[str, str]] = []

    async def scenario():
        manager = local_manager(unload_requester=lambda p, m: calls.append((p, m)))
        lease = await manager.acquire("p-local", "m1")
        outcome = await manager.release(lease)
        return outcome

    outcome = run(scenario())
    assert outcome == "skipped"
    assert calls == []  # 未发起任何卸载请求


def test_unload_unloaded_when_requester_confirms():
    async def scenario():
        manager = ModelResourceManager(
            capabilities={"p-x": ProviderCapabilities("cloud", 4, True)},
            unload_requester=lambda p, m: True,
        )
        lease = await manager.acquire("p-x", "m1")
        return await manager.release(lease)

    assert run(scenario()) == "unloaded"


def test_unload_refused_when_requester_declines():
    async def scenario():
        manager = ModelResourceManager(
            capabilities={"p-x": ProviderCapabilities("cloud", 4, True)},
            unload_requester=lambda p, m: False,
        )
        lease = await manager.acquire("p-x", "m1")
        return await manager.release(lease)

    assert run(scenario()) == "refused"


def test_unload_deferred_when_requester_defers():
    async def scenario():
        manager = ModelResourceManager(
            capabilities={"p-x": ProviderCapabilities("cloud", 4, True)},
            unload_requester=lambda p, m: "deferred",
        )
        lease = await manager.acquire("p-x", "m1")
        return await manager.release(lease)

    assert run(scenario()) == "deferred"


def test_unload_skipped_when_other_lease_alive():
    """仍有其它租约占用模型 → 不卸载。"""
    calls: list[tuple[str, str]] = []

    async def scenario():
        manager = ModelResourceManager(
            capabilities={"p-x": ProviderCapabilities("cloud", 4, True)},
            unload_requester=lambda p, m: calls.append((p, m)) or True,
        )
        first = await manager.acquire("p-x", "m1")
        second = await manager.acquire("p-x", "m1")
        outcome = await manager.release(first)
        await manager.release(second)
        return outcome

    assert run(scenario()) == "skipped"
    assert calls == [("p-x", "m1")]  # 只在最后一个租约释放时卸载一次


def test_unload_requester_exception_is_contained():
    async def scenario():
        def boom(p, m):
            raise RuntimeError("provider 炸了")

        manager = ModelResourceManager(
            capabilities={"p-x": ProviderCapabilities("cloud", 4, True)},
            unload_requester=boom,
        )
        lease = await manager.acquire("p-x", "m1")
        return await manager.release(lease)

    assert run(scenario()) == "refused"


# ---------------------------------------------------------------------------
# status()
# ---------------------------------------------------------------------------

def test_status_reports_models_leases_and_queue():
    async def scenario():
        manager = local_manager()
        lease = await manager.acquire("p-local", "m1")
        waiter = asyncio.create_task(manager.acquire("p-local", "m2", timeout=5))
        await asyncio.sleep(0.05)

        status = manager.status()
        provider = status["providers"]["p-local"]
        assert provider["active_leases"] == 1
        assert provider["queued"] == 1
        assert provider["models"] == ["m1"]
        assert provider["model_count"] == 1
        assert provider["max_concurrency"] == 1
        assert provider["kind"] == "local"
        assert status["totals"]["queued"] == 1

        await manager.release(lease)
        got = await asyncio.wait_for(waiter, timeout=2)
        await manager.release(got)
        return status

    status = run(scenario())
    assert status["providers"]["p-local"]["queued"] == 1


def test_status_tracks_wait_duration():
    async def scenario():
        manager = local_manager()
        lease = await manager.acquire("p-local", "m1")
        waiter = asyncio.create_task(manager.acquire("p-local", "m2", timeout=5))
        await asyncio.sleep(0.1)
        await manager.release(lease)
        got = await asyncio.wait_for(waiter, timeout=2)
        await manager.release(got)
        return manager.status()

    status = run(scenario())
    assert status["providers"]["p-local"]["max_wait_ms"] >= 50


# ---------------------------------------------------------------------------
# 代码审查项：绝不允许进程终止
# ---------------------------------------------------------------------------

_FORBIDDEN_MODULES = {"os", "subprocess", "psutil", "signal", "multiprocessing"}
_FORBIDDEN_CALLS = {"kill", "terminate", "taskkill", "killpg", "TerminateProcess"}


def _package_dir() -> Path:
    return (
        Path(__file__).resolve().parents[2]
        / "src"
        / "nexus_ai"
        / "services"
        / "providers"
    )


def test_no_process_termination_apis_in_providers_package():
    """ADR-07 代码审查：Provider 包内不得 import 或调用任何进程终止手段。

    基于 AST 判定（而非字符串匹配），因此文档字符串里提到"禁止 os.kill"
    之类的说明不会被误判。
    """
    import ast

    offenders: list[str] = []
    for path in _package_dir().glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root in _FORBIDDEN_MODULES:
                        offenders.append(f"{path.name}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                if root in _FORBIDDEN_MODULES:
                    offenders.append(f"{path.name}: from {node.module} import ...")
            elif isinstance(node, ast.Attribute) and node.attr in _FORBIDDEN_CALLS:
                offenders.append(f"{path.name}: .{node.attr}() 调用")
    assert not offenders, "发现进程终止调用：" + "; ".join(offenders)


def test_resource_module_does_not_import_process_modules():
    """resource.py 不得 import os / subprocess / psutil。"""
    import ast

    tree = ast.parse(
        (_package_dir() / "resource.py").read_text(encoding="utf-8")
    )
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert not (imported & _FORBIDDEN_MODULES), f"resource.py 引入了 {imported}"
