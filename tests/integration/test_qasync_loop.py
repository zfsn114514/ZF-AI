"""qasync 循环封装测试：安装、驱动、跨线程提交。"""
from __future__ import annotations

import asyncio
import concurrent.futures
import threading

import pytest

from nexus_ai.runtime.qasync_loop import install_qasync, submit_to_loop


@pytest.mark.integration
@pytest.mark.gui
def test_install_qasync_returns_installed_loop(qtbot) -> None:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    loop = install_qasync(app)
    try:
        assert isinstance(loop, asyncio.AbstractEventLoop)
        assert asyncio.get_event_loop_policy().get_event_loop() is loop
    finally:
        asyncio.set_event_loop(None)


@pytest.mark.integration
@pytest.mark.gui
def test_run_until_complete_on_qasync_loop(qtbot) -> None:
    """with loop: 内 run_until_complete 可正常驱动协程（qasync 标准用法）。"""
    from PySide6.QtWidgets import QApplication

    import qasync

    app = QApplication.instance() or QApplication([])
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    done: list[str] = []

    async def startup() -> str:
        await asyncio.sleep(0)
        done.append("startup")
        return "ok"

    try:
        with loop:
            result = loop.run_until_complete(startup())
        assert result == "ok"
        assert done == ["startup"]
    finally:
        asyncio.set_event_loop(None)


@pytest.mark.integration
@pytest.mark.gui
def test_submit_to_loop_from_same_thread(qtbot) -> None:
    """循环所属线程内提交：等价 create_task，返回 asyncio.Future。"""
    from PySide6.QtWidgets import QApplication

    import qasync

    app = QApplication.instance() or QApplication([])
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    try:
        with loop:

            async def value() -> int:
                await asyncio.sleep(0)
                return 42

            fut = loop.run_until_complete(_submit_and_wait(loop, value()))
            assert fut.result() == 42
    finally:
        asyncio.set_event_loop(None)


async def _submit_and_wait(loop, coro):
    fut = submit_to_loop(loop, coro)
    assert isinstance(fut, asyncio.Future)
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    return fut


@pytest.mark.integration
@pytest.mark.gui
def test_submit_to_loop_from_worker_thread(qtbot) -> None:
    """工作线程提交：run_coroutine_threadsafe，结果可跨线程取回。"""
    from PySide6.QtWidgets import QApplication

    import qasync

    app = QApplication.instance() or QApplication([])
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    results: list[int] = []
    errors: list[str] = []

    async def compute() -> int:
        await asyncio.sleep(0.01)
        return 7

    try:
        with loop:
            loop.run_until_complete(_drive(loop, compute, results, errors))
        assert errors == []
        assert results == [7]
    finally:
        asyncio.set_event_loop(None)


async def _drive(loop, coro_factory, results, errors) -> None:
    """工作线程提交 → 回到循环线程 await 结果（绝不阻塞循环线程）。"""
    holder: dict = {}

    def _worker() -> None:
        holder["fut"] = submit_to_loop(loop, coro_factory())

    t = threading.Thread(target=_worker)
    t.start()
    t.join(timeout=2.0)
    fut = holder.get("fut")
    assert fut is not None
    assert isinstance(fut, concurrent.futures.Future)  # 工作线程路径
    try:
        results.append(await asyncio.wait_for(asyncio.wrap_future(fut), 5.0))
    except Exception as exc:  # noqa: BLE001  # pragma: no cover
        errors.append(str(exc))
