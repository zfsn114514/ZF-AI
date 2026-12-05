"""types.py 协作约定测试：core 缺失时回退定义，就绪时自动切换。"""
from __future__ import annotations

import nexus_ai.db.types as db_types


def test_fallback_dataclasses_shape_matches_interface_contract() -> None:
    """与 ui/viewmodels/interfaces.py 的回退定义字段同构。"""
    import dataclasses

    from nexus_ai.ui.viewmodels import interfaces

    for name in ("Character", "ChatMessage", "ProviderConfig"):
        ours = {f.name for f in dataclasses.fields(getattr(db_types, name))}
        contract = {f.name for f in dataclasses.fields(getattr(interfaces, name))}
        assert ours == contract, name


def test_core_flag_reflects_availability() -> None:
    try:
        import nexus_ai.core.models  # noqa: F401

        assert db_types.CORE_MODELS_READY is True
    except ImportError:
        assert db_types.CORE_MODELS_READY is False
        c = db_types.Character(id="1", name="回退")
        assert c.tags == [] and c.persona == ""
        m = db_types.ChatMessage(id="1", role="user", content="x")
        assert m.streaming is False and m.timestamp == "" and m.error == ""
        p = db_types.ProviderConfig(id="1", name="P")
        assert p.provider_type == "openai_compatible" and p.enabled is True
