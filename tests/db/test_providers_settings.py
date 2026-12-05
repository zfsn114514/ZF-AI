"""ProviderRepository 与 SettingsRepository 测试。"""
from __future__ import annotations

from nexus_ai.db.repositories import (
    ProviderRepositoryProtocol,
    SettingsRepositoryProtocol,
)
from nexus_ai.db.types import ProviderConfig


def test_provider_crud_roundtrip(db) -> None:
    config = ProviderConfig(
        id="p1", name="OpenRouter", provider_type="openai_compatible",
        base_url="https://openrouter.ai/api/v1", api_key="ref://keystore/or-1",
        model_id="deepseek-chat", enabled=True,
    )
    assert db.providers.save(config) is config

    fetched = db.providers.get("p1")
    assert fetched is not None
    assert fetched.api_key == "ref://keystore/or-1"
    assert fetched.model_id == "deepseek-chat"

    assert [p.id for p in db.providers.list()] == ["p1"]

    db.providers.delete("p1")
    assert db.providers.get("p1") is None
    assert db.providers.list() == []


def test_provider_save_updates_existing(db) -> None:
    db.providers.save(ProviderConfig(id="p1", name="A", enabled=True))
    db.providers.save(ProviderConfig(id="p1", name="A v2", enabled=False))
    fetched = db.providers.get("p1")
    assert fetched is not None
    assert fetched.name == "A v2"
    assert fetched.enabled is False


def test_provider_get_missing_returns_none(db) -> None:
    assert db.providers.get("ghost") is None


def test_settings_roundtrip_json_types(db) -> None:
    cases: list[tuple[str, object]] = [
        ("string", "dark"),
        ("int", 42),
        ("float", 3.14),
        ("bool", False),
        ("null", None),
        ("list", [1, "two", {"three": 3}]),
        ("dict", {"theme": {"mode": "dark"}, "sizes": [12, 14]}),
        ("中文", "中文值不会被转义成 \\u 序列"),
    ]
    for key, value in cases:
        db.settings.set(key, value)
        assert db.settings.get(key) == value


def test_settings_default_on_missing(db) -> None:
    assert db.settings.get("missing") is None
    assert db.settings.get("missing", "fallback") == "fallback"


def test_settings_overwrite(db) -> None:
    db.settings.set("k", "old")
    db.settings.set("k", "new")
    assert db.settings.get("k") == "new"


def test_settings_protocol_satisfied(db) -> None:
    assert isinstance(db.settings, SettingsRepositoryProtocol)
    assert isinstance(db.providers, ProviderRepositoryProtocol)
