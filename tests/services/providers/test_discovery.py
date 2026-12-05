"""本地模型服务探测与"一键接入本地模型"。

覆盖：
* 探测到可达的本地服务（对着假服务器）→ 返回 base_url 与模型列表；
* 探测不到 → 返回空列表，**不抛异常**；
* ``auto_configure_local`` 在没有 Provider 时写一条启用中的配置；
* 已有 Provider 时**不覆盖**用户配置。
"""
from __future__ import annotations

import importlib.util
import pathlib

import pytest

from nexus_ai.services.providers import discovery
from nexus_ai.services.providers.service import ProviderServiceImpl
from nexus_ai.ui.viewmodels.interfaces import ProviderConfig

pytestmark = pytest.mark.requires_network


def _load_fake_server():
    """按路径加载本目录的假服务器。

    ``tests/services/chat/fake_server.py`` 与本目录同名，pytest 的
    ``sys.path`` 顺序会让 ``import fake_server`` 拿到另一个——只能按路径加载。
    """
    path = pathlib.Path(__file__).with_name("fake_server.py")
    spec = importlib.util.spec_from_file_location("providers_fake_server", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.FakeProviderServer


@pytest.fixture
def fake_local(monkeypatch):
    """把候选地址指向本地假服务器（OpenAI 兼容的 /models）。"""
    FakeProviderServer = _load_fake_server()

    with FakeProviderServer() as server:
        host, port = server.httpd.server_address[:2]
        candidate = discovery._Candidate(
            "假本地服务", f"http://{host}:{port}/v1"
        )
        monkeypatch.setattr(discovery, "LOCAL_CANDIDATES", (candidate,))
        yield server


def test_detect_local_servers_returns_models(fake_local):
    servers = discovery.detect_local_servers(timeout=5.0, scan=False)
    assert len(servers) == 1
    server = servers[0]
    assert server.name == "假本地服务"
    assert server.base_url.startswith("http://127.0.0.1:")
    assert "fake-mini" in server.models


def test_detect_local_servers_never_raises(monkeypatch):
    """没有任何本地服务在跑 → 空列表，不抛异常。"""
    monkeypatch.setattr(
        discovery,
        "LOCAL_CANDIDATES",
        (discovery._Candidate("不存在", "http://127.0.0.1:9/v1"),),
    )
    assert discovery.detect_local_servers(timeout=0.5, scan=False) == []


def test_detect_local_servers_scans_loopback_ports(fake_local, monkeypatch):
    """候选端口之外，回环上的模型服务也要能被扫到（桌面端应用常换端口）。"""
    monkeypatch.setattr(discovery, "LOCAL_CANDIDATES", ())
    servers = discovery.detect_local_servers(timeout=5.0, scan=True)
    assert any("fake-mini" in s.models for s in servers)


def test_probe_endpoint_reports_dead_address():
    """探测一个没人监听的地址 → 空模型、不需要 Key、不抛异常。"""
    models, needs_key = discovery.probe_endpoint("http://127.0.0.1:9/v1", timeout=0.5)
    assert models == ()
    assert needs_key is False


def test_is_loopback_url():
    assert discovery.is_loopback_url("http://127.0.0.1:1234/v1") is True
    assert discovery.is_loopback_url("http://localhost:1234/v1") is True
    assert discovery.is_loopback_url("https://api.openai.com/v1") is False


def test_auto_configure_local_creates_enabled_provider(fake_local):
    service = ProviderServiceImpl()
    assert service.list_providers() == []

    config = service.auto_configure_local()
    assert config is not None
    assert config.enabled is True
    assert config.base_url.startswith("http://127.0.0.1:")
    assert config.model_id == "fake-mini"  # 取第一个模型

    saved = service.list_providers()
    assert len(saved) == 1
    assert saved[0].id == config.id


def test_auto_configure_local_keeps_existing_provider(fake_local):
    service = ProviderServiceImpl()
    existing = ProviderConfig(
        id="keep-me",
        name="用户自己的 Provider",
        base_url="https://api.example.com/v1",
        model_id="my-model",
        enabled=True,
    )
    service.save_provider(existing)

    assert service.auto_configure_local() is None
    saved = service.list_providers()
    assert len(saved) == 1
    assert saved[0].id == "keep-me"


def test_auto_configure_local_self_heals_dead_loopback(fake_local):
    """指向本机但连不上的地址 → 自愈到探测到的本地服务。"""
    service = ProviderServiceImpl()
    stale = ProviderConfig(
        id="stale",
        name="LM Studio（本地）",
        base_url="http://127.0.0.1:9/v1",  # 没人监听
        model_id="fake-mini",
        enabled=True,
    )
    service.save_provider(stale)

    healed = service.auto_configure_local()
    assert healed is not None
    assert healed.id == "stale"
    assert healed.base_url != "http://127.0.0.1:9/v1"
    assert healed.base_url.startswith("http://127.0.0.1:")
    assert healed.model_id == "fake-mini"


def test_auto_configure_local_does_not_touch_cloud_provider(fake_local):
    """云端 Provider 永远不会被本地服务覆盖。"""
    service = ProviderServiceImpl()
    cloud = ProviderConfig(
        id="cloud",
        name="云端",
        base_url="https://api.example.com/v1",
        model_id="my-model",
        enabled=True,
    )
    service.save_provider(cloud)

    assert service.auto_configure_local() is None
    assert service.list_providers()[0].base_url == "https://api.example.com/v1"
