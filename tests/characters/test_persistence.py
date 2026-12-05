"""持久化与工厂测试：仓库往返、落盘、工厂兜底与首启种子数据。"""
from __future__ import annotations

import pytest

from nexus_ai.core.models import Character
from nexus_ai.services.characters import (
    CharacterServiceImpl,
    create_character_service,
    preset_characters,
)

pytestmark = pytest.mark.integration


class TestRepositoryRoundTrip:
    def test_save_persists_after_flush(self, service, repo):
        saved = service.save_character(
            Character(id="persist-1", name="落盘角色", tags=["持久"])
        )
        assert service.flush() is True
        # 直接读仓库（绕过缓存）确认已落盘
        stored = repo.get(saved.id)
        assert stored is not None
        assert stored.name == "落盘角色"
        assert stored.tags == ["持久"]

    def test_delete_persists(self, service, repo):
        saved = service.save_character(Character(id="persist-2", name="将删"))
        service.flush()
        service.delete_character(saved.id)
        service.flush()
        assert repo.get(saved.id) is None

    def test_reopen_service_sees_persisted_data(self, service, repo):
        """关闭旧服务 → 同一仓库新建服务 → 数据仍在（含后台写入顺序）。"""
        a = service.save_character(Character(id="reopen-1", name="A"))
        b = service.save_character(Character(id="reopen-2", name="B"))
        service.delete_character(b.id)
        service.close()  # 排空写队列

        reopened = CharacterServiceImpl(repo)
        try:
            assert {c.id for c in reopened.list_characters()} == {"reopen-1"}
            assert reopened.get_character(a.id).name == "A"
        finally:
            reopened.close()

    def test_save_order_preserved_by_single_worker(self, service, repo):
        """同一 id 连续覆盖：后台单线程保证最终值为最后一次写入。"""
        for i in range(20):
            service.save_character(Character(id="order-1", name=f"版本{i}"))
        service.close()
        assert repo.get("order-1").name == "版本19"


class TestFactory:
    def test_factory_without_db_falls_back_to_memory(self):
        """Agent 02 未就绪（nexus_ai.db 缺失）：工厂兜底内存仓库且可用。"""
        svc = create_character_service()
        try:
            assert svc.list_characters()  # 已种子化，非空
            saved = svc.save_character(Character(id="", name="兜底可用"))
            assert svc.get_character(saved.id) is saved
        finally:
            svc.close()

    def test_factory_seeds_presets_when_empty(self, repo):
        svc = create_character_service(repo)
        try:
            characters = svc.list_characters()
            assert [c.id for c in characters] == [c.id for c in preset_characters()]
        finally:
            svc.close()

    def test_factory_does_not_duplicate_existing_data(self, repo):
        """库里已有数据时不再种子（幂等）。"""
        first = create_character_service(repo)
        first.close()
        second = create_character_service(repo)
        try:
            assert len(second.list_characters()) == len(preset_characters())
        finally:
            second.close()

    def test_factory_explicit_repo_used(self, repo):
        svc = create_character_service(repo)
        try:
            saved = svc.save_character(Character(id="", name="显式仓库"))
            svc.flush()
            assert repo.get(saved.id) is not None
        finally:
            svc.close()

    def test_factory_seed_can_be_disabled(self, repo):
        svc = create_character_service(repo, seed=False)
        try:
            assert svc.list_characters() == []
        finally:
            svc.close()
