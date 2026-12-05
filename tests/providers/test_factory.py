"""工厂函数与 runtime.registry 探测测试。"""
from __future__ import annotations

import pytest

from nexus_ai.services.providers import (
    create_model_resource_manager,
    create_model_router,
    create_provider_service,
)
from nexus_ai.ui.viewmodels.interfaces import ProviderService


def test_create_provider_service_is_zero_arg_and_satisfies_protocol():
    service = create_provider_service()
    assert isinstance(service, ProviderService)
    assert service.list_providers() == []
    assert service.get_status().state == "disconnected"
    service.close()


def test_create_provider_service_is_discoverable_by_registry():
    """runtime.registry 按约定名探测 providers 槽位。"""
    from nexus_ai.runtime.registry import ServiceRegistry

    registry = ServiceRegistry()
    services = registry.build_services()
    report = next(r for r in registry.reports if r.slot == "providers")
    assert report.source == "real", report.detail
    assert isinstance(services.providers, ProviderService)
    registry.close_real_services()


def test_create_model_router_is_usable():
    router = create_model_router()
    resolved = router.resolve("char-lin")
    assert resolved.source in ("provider_default", "fallback")


def test_create_model_resource_manager_is_usable():
    manager = create_model_resource_manager()
    status = manager.status()
    assert "providers" in status
    assert "totals" in status


def test_factory_never_raises_even_without_database(monkeypatch):
    """持久层不可用时工厂必须照常返回可用实例。"""
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("nexus_ai.db"):
            raise ImportError("模拟数据库模块缺失")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    service = create_provider_service()
    assert isinstance(service, ProviderService)
    service.close()
