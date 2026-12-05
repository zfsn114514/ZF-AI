"""tests/providers 共用夹具。"""
from __future__ import annotations

import pytest

from nexus_ai.services.providers.repository import (
    InMemoryModelBindingRepository,
    InMemoryProviderRepository,
)
from nexus_ai.ui.viewmodels.interfaces import ProviderConfig


def make_provider(
    provider_id: str = "p1",
    *,
    name: str = "测试 Provider",
    provider_type: str = "openai_compatible",
    model_id: str = "default-model",
    enabled: bool = True,
) -> ProviderConfig:
    return ProviderConfig(
        id=provider_id,
        name=name,
        provider_type=provider_type,
        base_url="http://127.0.0.1:11434",
        api_key="sk-test",
        model_id=model_id,
        enabled=enabled,
    )


@pytest.fixture()
def provider_repo():
    return InMemoryProviderRepository()


@pytest.fixture()
def binding_repo():
    return InMemoryModelBindingRepository()


@pytest.fixture()
def populated_repo(provider_repo):
    """含两个 Provider：p1 启用（云端）、p2 禁用（本地）。"""
    provider_repo.save(make_provider("p1", model_id="cloud-model"))
    provider_repo.save(
        make_provider("p2", provider_type="ollama", model_id="local-model", enabled=False)
    )
    return provider_repo
