"""枚举本机正在监听的 TCP 端口。

为什么单独放在 core
------------------
桌面端模型应用（LM Studio / Bionic / 各类"一键启动"壳）经常不监听固定
端口——重启一次就换一个。只探几个写死的端口等于赌运气，所以需要把
"本机在听哪些端口"这件事查出来。

放在 ``core`` 而不是 ``services/providers``，是因为 Provider 包有一条
架构红线（ADR-07）：包内不得 import / 调用任何具备"操作其他进程"
能力的模块（``os`` / ``subprocess`` / ``psutil`` …）。端口枚举必须
依赖这些模块，因此下沉到 core，由服务层调用。

实现
----
* 优先用 ``psutil``（装了就有，更准）；
* 没有 psutil 时，Windows 上退化为解析 ``netstat -ano``；
* 两者都没有则返回空列表（调用方只保留已知候选端口的快速路径）。

本模块**只读**，不结束、不修改任何进程。
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

__all__ = ["listening_loopback_ports"]

#: 允许出现在监听列表里的本地地址（0.0.0.0 / :: 也会绑定到回环）
_LOCAL_HOSTS = frozenset({"127.0.0.1", "0.0.0.0", "::", "::1", "[::]"})


def _via_psutil() -> list[int]:
    try:
        import psutil
    except Exception:  # noqa: BLE001 - 没装 psutil 就走 netstat
        return []

    ports: set[int] = set()
    try:
        connections = psutil.net_connections(kind="tcp")
    except Exception as exc:  # noqa: BLE001 - 权限不足等
        logger.debug("psutil 枚举端口失败：%s", type(exc).__name__)
        return []
    for conn in connections:
        if conn.status != psutil.CONN_LISTEN or not conn.laddr:
            continue
        if conn.laddr[0] not in _LOCAL_HOSTS:
            continue
        try:
            ports.add(int(conn.laddr[1]))
        except Exception:  # noqa: BLE001
            continue
    return sorted(ports)


def _via_netstat() -> list[int]:
    from nexus_ai.core.winproc import run_hidden

    try:
        # 无控制台窗口启动（GUI 程序里 netstat 会弹出黑色窗口）
        result = run_hidden(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("netstat 枚举端口失败：%s", type(exc).__name__)
        return []

    ports: set[int] = set()
    for line in (result.stdout or "").splitlines():
        if "LISTENING" not in line.upper():
            continue
        parts = line.split()
        if len(parts) < 4 or ":" not in parts[1]:
            continue
        host, _, port_text = parts[1].rpartition(":")
        if host not in _LOCAL_HOSTS:
            continue
        try:
            ports.add(int(port_text))
        except ValueError:
            continue
    return sorted(ports)


def listening_loopback_ports() -> list[int]:
    """列出本机正在监听的 TCP 端口（升序）。

    Returns:
        端口号列表；无法枚举时返回空列表。**本函数永不抛异常。**
    """
    ports = _via_psutil()
    if ports:
        return ports
    return _via_netstat()
