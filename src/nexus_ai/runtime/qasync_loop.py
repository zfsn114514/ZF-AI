"""qasync 事件循环装配与跨线程协程调度。

为什么需要它
------------
ZF AI 的 UI 主循环即 asyncio 循环：主控用 ``qasync.QEventLoop(app)``
作为全局事件循环后，Qt 事件与协程共用同一线程（GUI 线程）。

服务层协程如何被安全调度（与 ``nexus_ai.ui.async_runner.schedule_coro``
的兼容逻辑对齐）
--------------------------------------------------------------------
* **GUI 线程**：qasync 循环安装后，``asyncio.get_running_loop()`` 返回的就是
  qasync 循环，``schedule_coro`` / ``loop.create_task`` 直接可用。
* **工作线程**（服务回调、QThreadPool 任务等）：**禁止**在工作线程直接
  ``create_task`` 或 ``asyncio.run`` 操纵 UI 相关对象；应使用
  :func:`submit_to_loop`（内部为 ``asyncio.run_coroutine_threadsafe``）把协程
  投递回 qasync 循环，结果通过 ``concurrent.futures.Future`` 取回。

主控入口示例（Agent 01 的 main.py 调用方式）
--------------------------------------------
    app = create_application()
    loop = install_qasync(app)
    with loop:
        loop.run_until_complete(startup_and_show())   # 装配 + show 主窗口
        loop.run_forever()                            # 进入 Qt/asyncio 主循环
"""
from __future__ import annotations

import asyncio
import concurrent.futures
from typing import Coroutine, Any

try:  # qasync 为 pyproject 声明的运行时依赖；缺失时给出可读错误而非裸 ImportError
    import qasync
except ImportError as _exc:  # pragma: no cover - 依赖缺失属环境问题
    raise ImportError(
        "nexus_ai.runtime.qasync_loop 需要 qasync（pyproject dependencies 已声明）。"
        "请执行: pip install qasync"
    ) from _exc

__all__ = ["install_qasync", "run_with_qasync", "submit_to_loop"]


def install_qasync(app) -> qasync.QEventLoop:
    """创建 qasync 事件循环并设为当前线程的 asyncio 循环。

    Args:
        app: ``QApplication`` 实例。

    Returns:
        已安装（``asyncio.set_event_loop``）的 ``qasync.QEventLoop``。
    """
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    return loop


def run_with_qasync(app, coro: Coroutine[Any, Any, Any] | None = None) -> None:
    """安装 qasync 循环并驱动应用主循环（阻塞直至 ``loop.stop()``）。

    Args:
        app: ``QApplication`` 实例。
        coro: 可选的启动协程（如「装配服务 + 显示主窗口」），先于主循环执行。
    """
    loop = install_qasync(app)
    try:
        with loop:
            if coro is not None:
                loop.run_until_complete(coro)
            loop.run_forever()
    finally:
        asyncio.set_event_loop(None)


def submit_to_loop(
    loop: asyncio.AbstractEventLoop,
    coro: Coroutine[Any, Any, Any],
) -> asyncio.Future | concurrent.futures.Future:
    """把协程安全投递到 qasync 循环，自动区分调用线程。

    * 调用线程**就是**循环所属线程：返回 ``asyncio.Future``（等价 create_task）。
    * 调用线程是**其他线程**：使用 ``run_coroutine_threadsafe``，
      返回 ``concurrent.futures.Future``（支持 ``result(timeout=...)``）。
    """
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None

    if running is loop:
        return asyncio.ensure_future(coro, loop=loop)
    return asyncio.run_coroutine_threadsafe(coro, loop)

