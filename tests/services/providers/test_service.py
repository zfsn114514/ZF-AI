"""service.py 测试：状态机、广播、test_connection 成功/失败/取消、多 Provider。"""
from __future__ import annotations

import threading
import time
from collections import deque

import pytest

from nexus_ai.services.providers import ProviderServiceImpl
from nexus_ai.services.providers.repository import InMemoryProviderRepository
from nexus_ai.ui.viewmodels.interfaces import (
    ConnectionTestResult,
    ProviderConfig,
    ProviderService,
    ProviderStatus,
)

from .fake_server import FakeProviderServer

pytestmark = pytest.mark.requires_network


def make_config(base_url: str, *, api_key: str = "sk-correct", **kwargs) -> ProviderConfig:
    return ProviderConfig(
        id=kwargs.pop("id", ""),
        name=kwargs.pop("name", "本地测试 Provider"),
        provider_type=kwargs.pop("provider_type", "openai_compatible"),
        base_url=base_url,
        api_key=api_key,
        model_id=kwargs.pop("model_id", "fake-mini"),
        enabled=kwargs.pop("enabled", True),
    )


def wait_for(predicate, timeout: float = 8.0, interval: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


@pytest.fixture(scope="module")
def fake_server():
    with FakeProviderServer(auth_key="sk-correct") as server:
        yield server


@pytest.fixture()
def service():
    svc = ProviderServiceImpl(probe_timeout=8.0)
    yield svc
    svc.close()


# ---------------------------------------------------------------------------
# 协议与状态机
# ---------------------------------------------------------------------------

def test_isinstance_provider_service(service):
    assert isinstance(service, ProviderService)
    assert isinstance(InMemoryProviderRepository(), InMemoryProviderRepository)


def test_initial_status_disconnected(service):
    status = service.get_status()
    assert status.state == "disconnected"


def test_save_then_connected(fake_server, service):
    """保存启用配置 → connecting → connected，状态广播可观测。"""
    seen: list[str] = []
    service.subscribe_status(lambda s: seen.append(s.state))

    config = make_config(fake_server.base_url + "/v1")
    saved = service.save_provider(config)
    assert saved.id  # 工厂自动生成 id

    assert service.get_status().state == "connecting"
    assert wait_for(lambda: service.get_status().state == "connected")
    final = service.get_status()
    assert final.provider_name == "本地测试 Provider"
    assert final.model_id == "fake-mini"
    assert "连接成功" in final.detail
    assert seen[0] == "connecting" and "connected" in seen


def test_save_bad_url_goes_error(service):
    """探活失败 → error 状态；不影响其他方法继续可用。"""
    config = make_config("https://invalid.x/v1")
    service.save_provider(config)
    assert wait_for(lambda: service.get_status().state == "error")
    assert service.get_status().detail  # 中文错误信息

    # 失败不影响其他方法
    assert service.list_providers() != []
    good = make_config("http://127.0.0.1:1/v1", name="另一个")
    assert service.save_provider(good).id


def test_no_enabled_provider_disconnected(service):
    # 不需要真实服务器：禁用配置不触发探活，状态直接落在 disconnected
    service.save_provider(make_config("http://127.0.0.1:1/v1", enabled=False))
    status = service.get_status()
    assert status.state == "disconnected"
    assert "没有已启用" in status.detail


# ---------------------------------------------------------------------------
# test_connection
# ---------------------------------------------------------------------------

def test_test_connection_success(fake_server, service):
    results: deque[ConnectionTestResult] = deque()
    done = threading.Event()

    started = time.monotonic()
    test_id = service.test_connection(
        make_config(fake_server.base_url + "/v1"),
        lambda r: (results.append(r), done.set()),
    )
    assert test_id
    assert time.monotonic() - started < 1.0  # 立即返回，非阻塞

    assert done.wait(8.0)
    result = results[0]
    assert result.ok
    assert result.latency_ms > 0
    assert set(result.model_list) >= {"fake-mini", "fake-large"}


def test_test_connection_failure_message(fake_server, service):
    results: deque[ConnectionTestResult] = deque()
    done = threading.Event()
    service.test_connection(
        make_config(fake_server.base_url + "/v1", api_key="sk-wrong"),
        lambda r: (results.append(r), done.set()),
    )
    assert done.wait(8.0)
    result = results[0]
    assert not result.ok
    assert "认证失败" in result.message


def test_test_connection_invalid_host_within_10s_nonblocking(service):
    """base_url=https://invalid.x：调用立即返回，10s 内回调失败结果。"""
    results: deque[ConnectionTestResult] = deque()
    done = threading.Event()
    started = time.monotonic()
    service.test_connection(
        make_config("https://invalid.x/v1"),
        lambda r: (results.append(r), done.set()),
    )
    assert time.monotonic() - started < 1.0  # 非阻塞

    assert done.wait(10.0)
    elapsed = time.monotonic() - started
    assert not results[0].ok
    assert results[0].message
    assert elapsed < 10.0


def test_cancel_test_latency(fake_server, service):
    """取消延迟 < 200ms（留少量调度余量）。"""
    fake_server.behavior["models_delay"] = 3.0
    try:
        results: deque[ConnectionTestResult] = deque()
        done = threading.Event()
        test_id = service.test_connection(
            make_config(fake_server.base_url + "/v1"),
            lambda r: (results.append(r), done.set()),
        )
        time.sleep(0.3)  # 让探测真正起飞
        assert not done.is_set()

        cancel_started = time.monotonic()
        service.cancel_test(test_id)
        assert done.wait(2.0)
        cancel_elapsed = time.monotonic() - cancel_started

        assert results[0].cancelled
        assert "取消" in results[0].message
        assert cancel_elapsed < 0.2
    finally:
        fake_server.behavior["models_delay"] = 0


def test_result_delivered_exactly_once(fake_server, service):
    counter = {"n": 0}

    def on_result(_result: ConnectionTestResult) -> None:
        counter["n"] += 1

    test_id = service.test_connection(
        make_config(fake_server.base_url + "/v1"), on_result
    )
    assert wait_for(lambda: counter["n"] == 1)
    time.sleep(0.3)
    assert counter["n"] == 1
    # 结束后取消是 no-op，不产生第二次回调
    service.cancel_test(test_id)
    time.sleep(0.2)
    assert counter["n"] == 1


# ---------------------------------------------------------------------------
# 多 Provider 与广播
# ---------------------------------------------------------------------------

def test_first_enabled_is_active(fake_server, service):
    """多 Provider：以 enabled 的第一个为当前生效。"""
    service.save_provider(
        make_config("https://invalid.x/v1", name="失效的", id="p1")
    )
    assert wait_for(lambda: service.get_status().state == "error")

    service.save_provider(make_config(fake_server.base_url + "/v1", name="可用的", id="p2"))
    assert wait_for(lambda: service.get_status().state == "connected")
    assert service.get_status().provider_name == "可用的"


def test_status_broadcast_multiple_subscribers(fake_server, service):
    box_a: list[ProviderStatus] = []
    box_b: list[ProviderStatus] = []
    service.subscribe_status(box_a.append)
    service.subscribe_status(box_b.append)
    service.save_provider(make_config(fake_server.base_url + "/v1"))
    assert wait_for(lambda: service.get_status().state == "connected")
    assert box_a and box_b
    assert box_a[-1].state == box_b[-1].state == "connected"


def test_repository_roundtrip(fake_server):
    repo = InMemoryProviderRepository()
    svc = ProviderServiceImpl(repository=repo, probe_timeout=8.0)
    try:
        config = svc.save_provider(make_config(fake_server.base_url + "/v1", id="fixed-id"))
        assert config.id == "fixed-id"
        assert repo.get("fixed-id") is config
        assert any(c.id == "fixed-id" for c in svc.list_providers())
    finally:
        svc.close()


# ---------------------------------------------------------------------------
# 删除（新界面「模型服务」面板）
# ---------------------------------------------------------------------------

def test_delete_provider_falls_back_to_next_enabled():
    repo = InMemoryProviderRepository(
        [
            ProviderConfig(id="a", name="A", base_url="http://127.0.0.1:1/v1", model_id="m"),
            ProviderConfig(id="b", name="B", base_url="http://127.0.0.1:2/v1", model_id="m"),
        ]
    )
    svc = ProviderServiceImpl(repository=repo, probe_timeout=0.3)
    try:
        assert svc.delete_provider("a") is True
        assert svc.delete_provider("a") is False  # 第二次删除已经是 no-op
        assert [p.id for p in svc.list_providers()] == ["b"]
        # 生效配置回退到 B（探活可能失败，但名字必须是 B）
        assert svc.get_status().provider_name == "B"
    finally:
        svc.close()


def test_delete_last_enabled_goes_disconnected():
    repo = InMemoryProviderRepository(
        [ProviderConfig(id="only", name="Only", base_url="http://127.0.0.1:1/v1", model_id="m")]
    )
    svc = ProviderServiceImpl(repository=repo, probe_timeout=0.3)
    try:
        assert svc.delete_provider("only") is True
        assert svc.list_providers() == []
        assert svc.get_status().state == "disconnected"
    finally:
        svc.close()
