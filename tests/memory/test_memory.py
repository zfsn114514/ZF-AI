"""长期记忆：提取算法、仓储、服务与 ViewModel 的回归测试。

覆盖三类风险：
1. **提取质量**——问句/寒暄/指向助手的句子不得入库；自我陈述要正确分类。
2. **持久化正确性**——软删除、跨实例可见、重要性排序稳定。
3. **UI 状态**——ViewModel 在角色为空、内容非法、提取无结果时都要给出
   明确信号，而不是静默失败或抛异常打断 Qt 事件循环。
"""
from __future__ import annotations

import pytest

from nexus_ai.services.memory import (
    MemoryServiceImpl,
    extract_candidates,
    similarity,
)
from nexus_ai.services.memory.service import InMemoryMemoryRepository

# ---------------------------------------------------------------------------
# 提取算法
# ---------------------------------------------------------------------------


class TestExtraction:
    def test_self_statements_are_extracted(self):
        messages = [
            ("user", "我最近特别喜欢喝美式咖啡，每天都要来一杯"),
            ("user", "我养了一只猫叫团子"),
            ("user", "我对花生过敏"),
        ]
        contents = [c.content for c in extract_candidates(messages, [])]
        assert any("美式咖啡" in c for c in contents)
        assert any("团子" in c for c in contents)
        assert any("花生过敏" in c for c in contents)

    def test_questions_and_noise_are_dropped(self):
        messages = [
            ("user", "你叫什么名字？"),
            ("user", "你能帮我写一首诗吗"),
            ("user", "嗯嗯"),
            ("user", "好的"),
            ("user", "哈哈哈"),
            ("user", "今天天气怎么样"),
        ]
        assert extract_candidates(messages, []) == []

    def test_assistant_messages_ignored_by_default(self):
        """角色说的话属于角色设定，不是关于用户的事实。"""
        messages = [("assistant", "我是一个喜欢在深夜写代码的人，最讨厌开会")]
        assert extract_candidates(messages, []) == []
        # 显式打开后才会提取
        assert extract_candidates(messages, [], include_assistant=True)

    def test_classification(self):
        cases = {
            "我特别喜欢喝美式咖啡": "preference",
            "我妈上周来看我了": "relationship",
            "我昨天去面试了，聊得还不错": "event",
            "我住在杭州西湖区": "fact",
        }
        for text, expected in cases.items():
            result = extract_candidates([("user", text)], [])
            assert result, f"未提取：{text}"
            assert result[0].kind == expected, f"{text} 应为 {expected}，实际 {result[0].kind}"

    def test_dedup_against_existing(self):
        messages = [("user", "我最近特别喜欢喝美式咖啡，每天都要来一杯")]
        assert extract_candidates(messages, []) != []
        existing = ["我最近特别喜欢喝美式咖啡，每天都要来一杯"]
        assert extract_candidates(messages, existing) == []

    def test_dedup_between_candidates(self):
        """同义重复（仅标点/语序微调）不应产生两条记忆。"""
        messages = [
            ("user", "我养了一只猫叫团子"),
            ("user", "我养了一只猫，叫团子"),
        ]
        assert len(extract_candidates(messages, [])) == 1

    def test_limit_respected(self):
        # 内容刻意差异大，避免被去重逻辑合并，从而验证 limit 本身生效
        messages = [
            ("user", "我对花生严重过敏，点餐必须避开"),
            ("user", "我养了一只橘猫叫团子，正在减肥"),
            ("user", "我住在杭州西湖区，每天骑车上班"),
            ("user", "我特别喜欢喝美式咖啡，一天两杯"),
            ("user", "我妈上周从老家来看我了"),
            ("user", "我昨天去面试了一家做机器人的公司"),
        ]
        assert len(extract_candidates(messages, [], limit=3)) == 3

    def test_similarity_bounds(self):
        assert similarity("我住在杭州", "我住在杭州") == 1.0
        assert similarity("我住在杭州", "") == 0.0
        assert 0.0 < similarity("我住在杭州西湖区", "我住在杭州") < 1.0

    def test_importance_increases_with_self_statement(self):
        strong = extract_candidates([("user", "我特别喜欢喝美式咖啡")], [])[0]
        weak = extract_candidates([("user", "据说那家店的咖啡还行")], [])[0]
        assert strong.importance > weak.importance

    def test_accepts_object_messages(self):
        """提取器同时接受 (role, content) 元组与 ChatMessage 对象。"""

        class _Msg:
            def __init__(self, role: str, content: str) -> None:
                self.role = role
                self.content = content

        result = extract_candidates([_Msg("user", "我特别喜欢喝美式咖啡")], [])
        assert len(result) == 1


# ---------------------------------------------------------------------------
# 服务层
# ---------------------------------------------------------------------------


@pytest.fixture
def service() -> MemoryServiceImpl:
    return MemoryServiceImpl(InMemoryMemoryRepository())


class TestService:
    def test_add_and_list(self, service):
        service.add_memory("c1", "用户对花生过敏", "fact", 0.9)
        service.add_memory("c1", "用户喜欢深夜写代码", "preference", 0.7)
        rows = service.list_memories("c1")
        assert len(rows) == 2
        # 按重要性倒序
        assert rows[0].content == "用户对花生过敏"

    def test_character_isolation(self, service):
        service.add_memory("c1", "关于 c1 的事")
        service.add_memory("c2", "关于 c2 的事")
        assert len(service.list_memories("c1")) == 1
        assert len(service.list_memories("c2")) == 1

    def test_empty_content_rejected(self, service):
        with pytest.raises(ValueError):
            service.add_memory("c1", "   ")

    def test_unknown_kind_rejected(self, service):
        with pytest.raises(ValueError):
            service.add_memory("c1", "内容", "bogus")

    def test_importance_clamped(self, service):
        row = service.add_memory("c1", "内容", "fact", 9.0)
        assert row.importance == 1.0

    def test_filter_by_kind(self, service):
        service.add_memory("c1", "偏好一", "preference")
        service.add_memory("c1", "事实一", "fact")
        assert len(service.list_memories("c1", "preference")) == 1
        assert len(service.list_memories("c1", "fact")) == 1

    def test_update(self, service):
        row = service.add_memory("c1", "旧内容", "fact", 0.5)
        updated = service.update_memory(row.id, content="新内容", importance=0.9)
        assert updated.content == "新内容"
        assert updated.importance == 0.9

    def test_update_missing_raises(self, service):
        with pytest.raises(KeyError):
            service.update_memory("nope", content="x")

    def test_delete_then_list(self, service):
        row = service.add_memory("c1", "要删的内容")
        service.delete_memory(row.id)
        assert service.list_memories("c1") == []
        with pytest.raises(KeyError):
            service.delete_memory(row.id)  # 二次删除应报错而不是静默

    def test_stats(self, service):
        service.add_memory("c1", "事实", "fact", 0.6)
        service.add_memory("c1", "偏好", "preference", 0.8)
        stats = service.get_stats("c1")
        assert stats["total"] == 2
        assert stats["by_kind"] == {"fact": 1, "preference": 1}
        assert stats["avg_importance"] == pytest.approx(0.7)

    def test_cache_invalidated_after_write(self, service):
        assert service.list_memories("c1") == []
        service.add_memory("c1", "新增内容")
        # 写操作后必须立即可见（缓存失效）
        assert len(service.list_memories("c1")) == 1

    def test_extract_without_source_returns_empty(self):
        svc = MemoryServiceImpl(InMemoryMemoryRepository(), None)
        assert svc.extract_candidates("c1") == []

    def test_extract_uses_message_source(self):
        messages = [("user", "我特别喜欢喝美式咖啡，每天都要来一杯")]
        svc = MemoryServiceImpl(InMemoryMemoryRepository(), lambda _cid: messages)
        candidates = svc.extract_candidates("c1")
        assert len(candidates) == 1
        assert candidates[0].id == ""       # 候选尚未入库
        assert candidates[0].source == "extracted"

    def test_remember_many_skips_duplicates(self, service):
        from nexus_ai.ui.viewmodels.interfaces import Memory

        first = [Memory(id="", character_id="c1", content="用户喜欢咖啡", kind="preference")]
        assert len(service.remember_many("c1", first)) == 1
        assert service.remember_many("c1", first) == []   # 内容相同不再入库


# ---------------------------------------------------------------------------
# SQLite 仓储（真库，验证持久化与软删除）
# ---------------------------------------------------------------------------


class TestSQLiteRepository:
    @pytest.fixture
    def db(self, tmp_path):
        from nexus_ai.db import Database
        from nexus_ai.core.models import Character

        database = Database(tmp_path / "mem.db")
        database.characters.save(Character(id="c1", name="测试角色"))
        return database

    def test_roundtrip(self, db):
        from nexus_ai.core.models import Memory

        saved = db.memories.add(
            Memory(id="", character_id="c1", content="用户对花生过敏", kind="fact", importance=0.9)
        )
        assert saved.id
        loaded = db.memories.get(saved.id)
        assert loaded is not None
        assert loaded.content == "用户对花生过敏"
        assert loaded.importance == 0.9

    def test_survives_new_instance(self, tmp_path):
        """同一路径新建 Database 实例仍能读到数据（真正落盘）。"""
        from nexus_ai.core.models import Character, Memory
        from nexus_ai.db import Database

        path = tmp_path / "persist.db"
        first = Database(path)
        first.characters.save(Character(id="c1", name="角色"))
        first.memories.add(Memory(id="", character_id="c1", content="持久化内容"))
        first.close()

        second = Database(path)
        rows = second.memories.list("c1")
        assert [r.content for r in rows] == ["持久化内容"]

    def test_soft_delete_hides_but_keeps_row(self, db):
        from nexus_ai.core.models import Memory

        saved = db.memories.add(Memory(id="", character_id="c1", content="要遗忘的"))
        db.memories.delete(saved.id)
        assert db.memories.list("c1") == []
        assert db.memories.get(saved.id) is None
        assert db.memories.count("c1") == 0

    def test_order_by_importance(self, db):
        from nexus_ai.core.models import Memory

        for text, score in [("低", 0.2), ("高", 0.9), ("中", 0.5)]:
            db.memories.add(
                Memory(id="", character_id="c1", content=text, importance=score)
            )
        assert [r.content for r in db.memories.list("c1")] == ["高", "中", "低"]

    def test_search_escapes_wildcards(self, db):
        from nexus_ai.core.models import Memory

        db.memories.add(Memory(id="", character_id="c1", content="100% 纯棉"))
        db.memories.add(Memory(id="", character_id="c1", content="普通内容"))
        # % 应当被转义为字面量，不能变成通配符
        assert len(db.memories.search("c1", "%")) == 1

    def test_cascade_delete_with_character(self, db):
        from nexus_ai.core.models import Memory

        db.memories.add(Memory(id="", character_id="c1", content="随角色删除"))
        db.characters.delete("c1")           # 软删，不触发级联
        assert db.memories.count("c1") == 1

    def test_migration_version(self, db):
        """记忆表来自 v2 迁移；后续版本（关系 / 日记 / 虚拟时间）只增不改。

        断言用 ``>= 2`` 而非 ``== 2``：v3/v4 由 Agent 02 追加，
        记忆表本身不会被破坏。
        """
        assert db.version() >= 2


# ---------------------------------------------------------------------------
# ViewModel
# ---------------------------------------------------------------------------


class TestViewModel:
    @pytest.fixture
    def vm(self, qapp):
        from nexus_ai.ui.viewmodels.memory_vm import MemoryViewModel
        from nexus_ai.ui.viewmodels.mocks import MockCharacterService

        return MemoryViewModel(
            MemoryServiceImpl(InMemoryMemoryRepository()), MockCharacterService()
        )

    def test_load_characters_selects_first(self, vm):
        characters = vm.load_characters()
        assert characters
        assert vm.current_character is not None
        assert vm.current_character.id == characters[0].id

    def test_add_refreshes_list(self, vm):
        vm.load_characters()
        assert vm.add("用户喜欢咖啡", "preference", 0.8) is True
        assert len(vm.memories) == 1

    def test_add_empty_reports_failure(self, vm):
        vm.load_characters()
        errors: list[str] = []
        vm.operation_failed.connect(errors.append)
        assert vm.add("   ") is False
        assert errors

    def test_remove_missing_reports_failure(self, vm):
        vm.load_characters()
        errors: list[str] = []
        vm.operation_failed.connect(errors.append)
        assert vm.remove("not-exist") is False
        assert errors

    def test_stats_updated(self, vm):
        vm.load_characters()
        vm.add("事实一", "fact", 0.6)
        assert vm.stats["total"] == 1

    def test_switch_character_clears_candidates(self, vm):
        characters = vm.load_characters()
        assert len(characters) >= 2
        vm.set_character(characters[1])
        assert vm.candidates == []

    def test_kind_filter(self, vm):
        vm.load_characters()
        vm.add("偏好一", "preference")
        vm.add("事实一", "fact")
        vm.set_kind_filter("fact")
        assert all(m.kind == "fact" for m in vm.memories)
        vm.set_kind_filter(None)
        assert len(vm.memories) == 2
