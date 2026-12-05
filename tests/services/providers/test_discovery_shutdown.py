"""本地服务探测的停机行为。

覆盖两件必须成立的事：

1. **退出后不留悬空线程**——后台探测线程是非守护线程，必须能被
   :func:`bootstrap.stop_background_probes` 收干净；
2. **解释器收尾不再崩溃**——探测线程会在进程收尾时收到停机信号，
   不再卡在 ``socket.connect`` 里撞上模块状态清理
   （Python 3.14 上实测触发 ``Windows fatal exception: access violation``）。
"""
from __future__ import annotations

import threading

import pytest

from nexus_ai.services.providers import discovery


@pytest.fixture(autouse=True)
def _fresh_shutdown_flag(monkeypatch):
    """每个用例都从"未停机"状态开始，结束后不污染其它用例。"""
    monkeypatch.setattr(discovery, "_shutdown", threading.Event())
    yield


def test_detect_returns_empty_after_shutdown():
    discovery.shutdown_discovery()
    assert discovery.detect_local_servers(timeout=0.2) == []


def test_probe_is_skipped_after_shutdown():
    discovery.shutdown_discovery()
    result = discovery._probe("http://127.0.0.1:1/v1", timeout=0.2)
    assert result.is_model_server is False
    assert result.models == ()


def test_shutdown_scan_executor_resets_shared_pool():
    discovery._shared_executor()
    assert discovery._executor is not None
    discovery.shutdown_scan_executor()
    assert discovery._executor is None


def test_auto_provider_thread_is_joinable_and_stopped():
    """探测线程必须是非守护线程，并且能被显式收尾。"""
    import bootstrap

    started = threading.Event()

    class _Providers:
        def auto_configure_local(self) -> None:
            started.set()

    class _Services:
        providers = _Providers()

    bootstrap._auto_provider_thread = None
    bootstrap._auto_configure_local_provider(_Services())
    thread = bootstrap._auto_provider_thread
    assert thread is not None
    assert thread.daemon is False, "守护线程会在解释器收尾时被直接放弃"
    assert started.wait(timeout=5.0)

    bootstrap.stop_background_probes(timeout=5.0)
    assert not thread.is_alive()
    assert bootstrap._auto_provider_thread is None
