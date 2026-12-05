"""CharacterServiceImpl 人格扩展测试：get/save/list_preset 与序列化往返。"""
from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from nexus_ai.core.models import Character
from nexus_ai.services.characters import PersonaSpec, preset_personas
from nexus_ai.services.characters.persona import PersonaSpec as Spec

pytestmark = pytest.mark.audit


class TestPersonaSerialization:
    def test_json_round_trip(self):
        spec = PersonaSpec(
            identity="花店老板",
            background="老城区的花店",
            speech_style="语速慢",
            values=("客人",),
            taboos=("去世",),
            quirks=("先递热饮",),
        )
        restored = PersonaSpec.from_json(spec.to_json())
        assert restored == spec

    def test_legacy_plain_text_falls_back_to_background(self):
        """V0.1 遗留的纯文本人格：解析失败 → 整体当作纯文本描述。"""
        legacy = "温柔的治愈系伙伴，说话轻声细语。"
        spec = PersonaSpec.from_json(legacy)
        assert spec.background == legacy
        assert spec.identity == ""
        assert not spec.is_empty()

    def test_empty_persona_is_empty(self):
        assert PersonaSpec.from_json("").is_empty()
        assert PersonaSpec.from_json("   ").is_empty()

    def test_invalid_json_types_ignored(self):
        spec = PersonaSpec.from_json('{"identity": 123, "values": "单个", "unknown": 1}')
        assert spec.identity == ""
        assert spec.values == ("单个",)

    def test_non_dict_json_falls_back_to_text(self):
        spec = PersonaSpec.from_json("[1, 2, 3]")
        assert spec.background == "[1, 2, 3]"

    def test_to_json_is_stable(self):
        spec = PersonaSpec(identity="a", values=("x",))
        assert spec.to_json() == spec.to_json()


class TestServicePersonaApi:
    def test_get_persona_from_saved_spec(self, service):
        service.save_character(Character(id="p1", name="测试角色"))
        spec = PersonaSpec(identity="退休船长", speech_style="慢条斯理")
        service.save_persona("p1", spec)
        loaded = service.get_persona("p1")
        assert loaded.identity == "退休船长"
        assert loaded.speech_style == "慢条斯理"

    def test_save_persona_persists_into_character_field(self, service):
        service.save_character(Character(id="p2", name="测试角色"))
        service.save_persona("p2", PersonaSpec(identity="退休船长"))
        character = service.get_character("p2")
        assert character.persona  # 已写入 JSON
        assert '"identity"' in character.persona

    def test_get_persona_legacy_character_returns_plain_text(self, service):
        service.save_character(Character(id="p3", name="老角色", persona="温柔的治愈系伙伴"))
        spec = service.get_persona("p3")
        assert spec.background == "温柔的治愈系伙伴"

    def test_get_persona_missing_character_returns_empty(self, service):
        assert service.get_persona("no-such-id").is_empty()

    def test_save_persona_missing_character_raises(self, service):
        with pytest.raises(KeyError):
            service.save_persona("no-such-id", PersonaSpec(identity="x"))

    def test_save_persona_returns_character(self, service):
        service.save_character(Character(id="p4", name="角色"))
        returned = service.save_persona("p4", PersonaSpec(identity="身份"))
        assert isinstance(returned, Character)
        assert returned.id == "p4"

    def test_existing_methods_signature_unchanged(self, service):
        """既有四个协议方法签名不得改变。"""
        import inspect

        assert list(inspect.signature(service.list_characters).parameters) == []
        assert list(inspect.signature(service.get_character).parameters) == ["character_id"]
        assert list(inspect.signature(service.save_character).parameters) == ["character"]
        assert list(inspect.signature(service.delete_character).parameters) == ["character_id"]


class TestPresetPersonas:
    def test_preset_personas_not_empty(self, service):
        templates = service.list_preset_personas()
        assert len(templates) >= 4
        assert all(isinstance(item, PersonaSpec) for item in templates)

    def test_preset_personas_have_structure(self, service):
        for spec in service.list_preset_personas():
            assert spec.identity
            assert spec.speech_style

    def test_preset_personas_are_copies(self, service):
        """预置人格是**不可变值对象**：调用方无法就地改坏模板库。

        ``PersonaSpec`` 是 frozen dataclass（改动应产生新对象），
        所以「副本」的保证方式是不可变 + 每次返回独立实例。
        """
        first = service.list_preset_personas()[0]
        with pytest.raises(FrozenInstanceError):
            first.identity = "被改坏了"  # type: ignore[misc]
        assert service.list_preset_personas()[0].identity != "被改坏了"
        assert service.list_preset_personas()[0] is not first

    def test_module_level_helper_matches_service(self, service):
        assert len(preset_personas()) == len(service.list_preset_personas())

    def test_preset_personas_serializable(self):
        for spec in preset_personas():
            assert PersonaSpec.from_json(spec.to_json()) == spec
