"""`ProviderServiceImpl.fetch_models`：只拉模型列表，供「扫描模型」使用。"""

from __future__ import annotations

import pytest

from nexus_ai.services.providers import ProviderServiceImpl
from nexus_ai.services.providers.client import ProviderProbeError
from nexus_ai.ui.viewmodels.interfaces import ProviderConfig

from .fake_server import FakeProviderServer


def _config(base_url: str, api_key: str = "sk-correct") -> ProviderConfig:
    return ProviderConfig(
        id="prov-test",
        name="测试",
        provider_type="openai_compatible",
        base_url=base_url,
        api_key=api_key,
        model_id="",
    )


def test_fetch_models_returns_server_models() -> None:
    with FakeProviderServer(auth_key="sk-correct") as server:
        models = ProviderServiceImpl().fetch_models(_config(server.base_url + "/v1"))
    assert set(models) == {"fake-mini", "fake-large", "fake-vision"}


def test_fetch_models_does_not_change_status() -> None:
    """扫描是只读操作：不能把全局状态从 disconnected 改成 connecting。"""
    service = ProviderServiceImpl()
    before = service.get_status().state
    with FakeProviderServer(auth_key="sk-correct") as server:
        service.fetch_models(_config(server.base_url + "/v1"))
    assert service.get_status().state == before


def test_fetch_models_requires_url() -> None:
    with pytest.raises(ValueError):
        ProviderServiceImpl().fetch_models(_config(""))


def test_fetch_models_surfaces_wrong_api_key() -> None:
    with FakeProviderServer(auth_key="sk-correct") as server:
        with pytest.raises(ProviderProbeError):
            ProviderServiceImpl().fetch_models(
                _config(server.base_url + "/v1", api_key="wrong-key")
            )
