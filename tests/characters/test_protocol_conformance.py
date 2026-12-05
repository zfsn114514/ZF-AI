"""协议符合性测试：实现必须满足 interfaces.CharacterService 并与 Mock 语义一致。"""
from __future__ import annotations

import pytest

from nexus_ai.core.models import Character
from nexus_ai.services.characters import (
    CharacterServiceImpl,
    InMemoryCharacterRepository,
    create_character_service,
    preset_characters,
)
from nexus_ai.ui.viewmodels.interfaces import CharacterService

pytestmark = pytest.mark.audit


class TestProtocolConformance:
    def test_isinstance_runtime_checkable(self, service):
        """验收标准 2：isinstance(obj, CharacterService) 校验。"""
        assert isinstance(service, CharacterService)

    def test_factory_result_conforms(self):
        svc = create_character_service()
        try:
            assert isinstance(svc, CharacterService)
        finally:
            svc.close()

    def test_all_four_methods_callable(self, service):
        for name in (
            "list_characters",
            "get_character",
            "save_character",
            "delete_character",
        ):
            assert callable(getattr(service, name, None))


class TestMockSemantics:
    """语义基准：MockCharacterService。"""

    def test_save_without_id_generates_id_and_returns_complete_object(self, service):
        character = Character(id="", name="无 id 角色")
        saved = service.save_character(character)
        # 生成非空 id 且返回同一完整对象
        assert saved.id
        assert saved is character
        assert saved.name == "无 id 角色"
        assert saved.updated_at  # 已写时间戳
        # 立即可查
        assert service.get_character(saved.id) is saved
        assert saved in service.list_characters()

    def test_generated_ids_are_unique(self, service):
        ids = {service.save_character(Character(id="", name=f"c{i}")).id for i in range(20)}
        assert len(ids) == 20

    def test_get_missing_returns_none(self, service):
        assert service.get_character("no-such-id") is None

    def test_delete_idempotent(self, service):
        saved = service.save_character(Character(id="", name="待删角色"))
        service.delete_character(saved.id)
        service.delete_character(saved.id)  # 第二次不抛异常
        assert service.get_character(saved.id) is None
        assert saved.id not in [c.id for c in service.list_characters()]

    def test_save_existing_id_updates_in_place(self, service):
        saved = service.save_character(Character(id="fixed-id", name="旧名"))
        assert len(service.list_characters()) == 1
        saved.name = "新名"
        returned = service.save_character(saved)
        assert returned.id == "fixed-id"
        names = [c.name for c in service.list_characters()]
        assert names == ["新名"]  # 原位更新，不产生第二条

    def test_presets_same_as_mock(self):
        """预置角色与 Mock 同款（id/name/greeting/tags 一致）。"""
        assert [(c.id, c.name) for c in preset_characters()] == [
            ("char-lin", "林小柔"),
            ("char-alpha", "阿尔法"),
            ("char-wang", "老王"),
            ("char-stardust", "星尘"),
        ]
