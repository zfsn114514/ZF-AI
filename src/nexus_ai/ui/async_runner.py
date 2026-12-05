"""轻量异步任务运行器。

职责：把「可能耗时」的服务调用放到线程池中执行，结果通过 Qt 信号
送回 GUI 线程，保证 UI 永不阻塞。业务侧的流式/异步回调契约见
``viewmodels.interfaces``（回调可来自任意线程，ViewModel 负责 marshal）。

另提供 ``schedule_coro``：如果项目运行在 qasync 集成的事件循环之上可直接
调度协程；否则回退到后台线程执行 asyncio.run，UI 层无需关心差异。
"""
from __future__ import annotations

import asyncio
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

_POOL = QThreadPool.globalInstance()


class _TaskSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class _Runnable(QRunnable):
    def __init__(self, fn: Callable[[], Any], signals: _TaskSignals) -> None:
        super().__init__()
        self._fn = fn
        self.signals = signals

    def run(self) -> None:  # pragma: no cover - 线程路径由测试间接覆盖
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 - 业务异常统一隔离到 UI 错误态
            traceback.print_exc()
            self.signals.failed.emit(str(exc))
        else:
            self.signals.finished.emit(result)


class AsyncRunner(QObject):
    """在线程池中执行 ``fn``，成功/失败回调均在 GUI 线程执行。

    实现：把 runnable 与其 signals 持有到任务完成后再释放，
    避免 Python 包装对象被提前 GC 导致回调丢失。
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)
        self._pending: list[_Runnable] = []

    def run(
        self,
        fn: Callable[[], Any],
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        signals = _TaskSignals()
        if on_success is not None:
            signals.finished.connect(on_success)
        if on_error is not None:
            signals.failed.connect(on_error)
        runnable = _Runnable(fn, signals)
        runnable.signals = signals  # 强引用，任务完成前不可回收

        def _cleanup(*_) -> None:
            if runnable in self._pending:
                self._pending.remove(runnable)

        signals.finished.connect(_cleanup)
        signals.failed.connect(_cleanup)
        self._pending.append(runnable)
        self._pool.start(runnable)


# 保留引用，防止线程池对象被提前回收
_keepalive_runners: list[AsyncRunner] = []


def schedule_coro(
    coro,
    on_success: Callable[[Any], None] | None = None,
    on_error: Callable[[str], None] | None = None,
) -> None:
    """调度一个协程且不阻塞 UI。

    * 若当前线程已运行 asyncio 事件循环（qasync 集成时即 Qt 主循环），
      直接 create_task，完成后回调。
    * 否则回退：把 ``asyncio.run(coro)`` 放进 AsyncRunner 线程池。
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None:
        _attach_done_callbacks(loop.create_task(coro), on_success, on_error)
        return

    runner = AsyncRunner()
    _keepalive_runners.append(runner)
    def _release_runner(*_) -> None:
        if runner in _keepalive_runners and not runner._pending:
            _keepalive_runners.remove(runner)

    runner.run(lambda: asyncio.run(coro), on_success, on_error)
    runnable = runner._pending[-1]
    runnable.signals.finished.connect(_release_runner)
    runnable.signals.failed.connect(_release_runner)


def _attach_done_callbacks(task, on_success, on_error) -> None:
    def _done(t) -> None:
        try:
            result = t.result()
        except Exception as exc:  # noqa: BLE001
            if on_error is not None:
                on_error(str(exc))
            return
        if on_success is not None:
            on_success(result)

    task.add_done_callback(_done)
