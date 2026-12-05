"""client.py 单元测试：成功路径、失败映射、超时与取消。"""
from __future__ import annotations

import threading
import time

import pytest

from nexus_ai.services.providers.client import (
    ProviderProbeError,
    normalize_base_url,
    probe_ollama,
    probe_openai_compatible,
    probe_provider,
)

from .fake_server import FakeProviderServer


@pytest.fixture(scope="module")
def fake_server():
    with FakeProviderServer(auth_key="sk-correct") as server:
        yield server


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------

def test_openai_success(fake_server):
    result = probe_openai_compatible(fake_server.base_url + "/v1", "sk-correct")
    assert result.ok
    assert "连接成功" in result.message
    assert result.latency_ms > 0
    assert set(result.model_list) == {"fake-mini", "fake-large", "fake-vision"}


def test_openai_chat_probe(fake_server):
    result = probe_openai_compatible(
        fake_server.base_url + "/v1", "sk-correct", chat_probe=True
    )
    assert result.ok
    assert "对话探活" in result.message


def test_openai_without_api_key():
    """服务端未配置密钥时不校验 Authorization。"""
    with FakeProviderServer(auth_key="") as open_server:
        result = probe_openai_compatible(open_server.base_url + "/v1", "")
    assert result.ok


def test_ollama_success(fake_server):
    result = probe_ollama(fake_server.base_url)
    assert result.ok
    assert result.model_list == ["qwen2.5:7b", "llama3.1:8b"]


def test_probe_provider_dispatch_ollama(fake_server):
    config = {
        "provider_type": "ollama",
        "base_url": fake_server.base_url,
        "api_key": "",
        "model_id": "",
    }
    result = probe_provider(config)
    assert result.ok
    assert result.model_list


def test_normalize_base_url():
    assert (
        normalize_base_url("  https://api.example.com/v1/  ")
        == "https://api.example.com/v1"
    )


# ---------------------------------------------------------------------------
# 失败映射
# ---------------------------------------------------------------------------

def test_auth_401_mapping(fake_server):
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_openai_compatible(fake_server.base_url + "/v1", "sk-wrong")
    assert excinfo.value.kind == "auth"
    assert "认证失败" in excinfo.value.message


def test_forbidden_403_mapping(fake_server):
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_openai_compatible(fake_server.base_url + "/v1/forbidden", "sk-correct")
    assert excinfo.value.kind == "forbidden"
    assert "403" in excinfo.value.message


def test_404_mapping(fake_server):
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_openai_compatible(fake_server.base_url, "sk-correct")
    assert excinfo.value.kind == "not_found"
    assert "接口不存在" in excinfo.value.message


def test_5xx_mapping(fake_server):
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_openai_compatible(fake_server.base_url + "/v1/broken", "sk-correct")
    assert excinfo.value.kind == "server"
    assert "服务器错误" in excinfo.value.message


def test_timeout_mapping(fake_server):
    fake_server.behavior["models_delay"] = 1.5
    try:
        started = time.monotonic()
        with pytest.raises(ProviderProbeError) as excinfo:
            probe_openai_compatible(
                fake_server.base_url + "/v1", "sk-correct", timeout=0.8
            )
        elapsed = time.monotonic() - started
    finally:
        fake_server.behavior["models_delay"] = 0

    assert excinfo.value.kind == "timeout"
    assert "超时" in excinfo.value.message
    assert elapsed < 3.0


def test_invalid_url_scheme():
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_openai_compatible("ftp://bad")
    assert excinfo.value.kind == "invalid_url"


def test_empty_base_url():
    config = {"provider_type": "openai_compatible", "base_url": "  ", "api_key": ""}
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_provider(config)
    assert excinfo.value.kind == "invalid_url"


def test_dns_failure_fast(monkeypatch):
    """无法解析的域名应快速失败（不依赖 10s 总预算），且信息中文可读。"""
    # 强制直连：若机器上配了系统代理，域名解析会交给代理，
    # 失败形态就变成代理侧的 SSL/连接错误，测不到本地 DNS 失败。
    monkeypatch.setattr(
        "nexus_ai.services.providers.client.should_bypass_proxy", lambda _url: True
    )
    started = time.monotonic()
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_openai_compatible("https://nexus-definitely-not-exist.invalid", timeout=10)
    elapsed = time.monotonic() - started
    # 失败类型取决于本机 DNS：正常是 dns；开了 Clash 之类的 fake-IP
    # 劫持（TUN 模式把任意域名解析到 198.18.0.0/15）时，连接会走到
    # 假 IP 上握手失败 → ssl。断言的重点是"快速失败"，不是具体类型。
    assert excinfo.value.kind in ("dns", "connection", "timeout", "ssl")
    assert elapsed < 10.0
    assert excinfo.value.message


# ---------------------------------------------------------------------------
# 取消
# ---------------------------------------------------------------------------

def test_cancel_during_request(fake_server):
    """飞行中的请求被取消后应在 200ms 级别返回。"""
    fake_server.behavior["models_delay"] = 2.0
    cancel_event = threading.Event()
    timer = threading.Timer(0.15, cancel_event.set)

    started = time.monotonic()
    timer.start()
    try:
        with pytest.raises(ProviderProbeError) as excinfo:
            probe_openai_compatible(
                fake_server.base_url + "/v1",
                "sk-correct",
                timeout=10,
                cancel_event=cancel_event,
            )
    finally:
        timer.cancel()
        fake_server.behavior["models_delay"] = 0
    elapsed = time.monotonic() - started

    assert excinfo.value.kind == "cancelled"
    assert "取消" in excinfo.value.message
    # 0.15s 触发取消 + ≤0.2s 轮询间隔
    assert 0.15 <= elapsed < 0.6


def test_cancel_before_request(fake_server):
    cancel_event = threading.Event()
    cancel_event.set()
    started = time.monotonic()
    with pytest.raises(ProviderProbeError) as excinfo:
        probe_openai_compatible(
            fake_server.base_url + "/v1", "sk-correct", cancel_event=cancel_event
        )
    assert excinfo.value.kind == "cancelled"
    assert time.monotonic() - started < 0.2
