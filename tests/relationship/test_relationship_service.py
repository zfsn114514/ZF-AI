"""RelationshipService 测试：数值规则、阶段迁移、方向性、情感估计。"""
from __future__ import annotations

import pytest

from nexus_ai.services.relationship import (
    STAGES,
    USER_SENTINEL_ID,
    InMemoryRelationshipRepository,
    Relationship,
    RelationshipService,
    create_relationship_service,
    estimate_sentiment,
)

pytestmark = pytest.mark.audit


@pytest.fixture
def service() -> RelationshipService:
    return RelationshipService(InMemoryRelationshipRepository())


class TestApplyInteractionMath:
    def test_affinity_increases_by_formula(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        assert rel.affinity == pytest.approx(0.05)

    def test_affinity_decreases_on_negative(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=-1.0)
        assert rel.affinity == pytest.approx(-0.05)

    def test_weight_scales_affinity(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=1.0, weight=2.0)
        assert rel.affinity == pytest.approx(0.10)

    def test_trust_follows_formula(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        # trust += (sentiment*0.5 + 0.5 - trust) * 0.02 * 1 = (1.0 - 0.5) * 0.02 = 0.01
        assert rel.trust == pytest.approx(0.51)

    def test_trust_decreases_on_negative_sentiment(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=-1.0)
        # trust += (-0.5 + 0.5 - 0.5) * 0.02 = -0.01
        assert rel.trust == pytest.approx(0.49)

    def test_trust_converges_toward_sentiment_target(self, service):
        """反复正面互动后，信任度收敛到 1.0 附近而非无限增长。"""
        rel = None
        for _ in range(200):
            rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        assert 0.9 < rel.trust <= 1.0
        assert rel.affinity == pytest.approx(1.0)

    def test_affinity_clamped_to_one(self, service):
        rel = None
        for _ in range(100):
            rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        assert rel.affinity <= 1.0

    def test_affinity_clamped_to_minus_one(self, service):
        rel = None
        for _ in range(100):
            rel = service.apply_interaction("c1", "__user__", sentiment=-1.0)
        assert rel.affinity >= -1.0

    def test_trust_clamped_to_zero(self, service):
        rel = None
        for _ in range(200):
            rel = service.apply_interaction("c1", "__user__", sentiment=-1.0)
        assert rel.trust >= 0.0

    def test_sentiment_clamped(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=5.0)
        assert rel.affinity == pytest.approx(0.05)

    def test_zero_weight_no_change(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=1.0, weight=0.0)
        assert rel.affinity == pytest.approx(0.0)
        assert rel.trust == pytest.approx(0.5)


class TestStageTransitions:
    def _push_to(self, service, target_affinity: float) -> Relationship:
        """把 affinity 推到目标附近（通过反复正面互动）。"""
        rel = None
        for _ in range(60):
            rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
            if rel.affinity >= target_affinity:
                break
        return rel

    def test_stage_acquaintance_at_neutral(self, service):
        rel = service.apply_interaction("c1", "__user__", sentiment=0.0)
        assert rel.stage == "acquaintance"

    def test_stage_friend_threshold(self, service):
        rel = self._push_to(service, 0.21)
        assert rel.affinity >= 0.2
        assert rel.stage == "friend"

    def test_stage_close_threshold(self, service):
        rel = self._push_to(service, 0.51)
        assert rel.affinity >= 0.5
        assert rel.stage == "close"

    def test_stage_intimate_requires_trust(self, service):
        """intimate 需要 affinity >= 0.8 **且** trust >= 0.7。

        trust 以 0.02 的系数向 1.0 收敛，比 affinity（每次 +0.05）慢，
        所以要互动足够多次两个条件才同时成立。
        """
        rel = None
        for _ in range(40):
            rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        assert rel.affinity >= 0.8
        assert rel.trust >= 0.7
        assert rel.stage == "intimate"

    def test_stage_never_downgrades_on_mild_negative(self, service):
        """普通冷淡不降级：一次 -0.2 互动仍保持 friend。"""
        service.apply_interaction("c1", "__user__", sentiment=1.0)
        rel = None
        for _ in range(6):
            rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        before = rel.stage
        rel = service.apply_interaction("c1", "__user__", sentiment=-0.2)
        assert rel.stage == before

    def test_stage_drops_one_step_on_hostile_interaction(self, service):
        """affinity < -0.3 时回落一档（不直接变陌生人）。"""
        rel = None
        for _ in range(6):
            rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        assert rel.stage == "friend"
        rel = service.apply_interaction("c1", "__user__", sentiment=-1.0)
        assert rel.stage == "acquaintance"

    def test_stage_never_below_stranger(self, service):
        rel = None
        for _ in range(10):
            rel = service.apply_interaction("c1", "__user__", sentiment=-1.0)
        assert rel.stage in STAGES
        assert STAGES.index(rel.stage) >= 0

    def test_stage_only_moves_one_step_down(self, service):
        rel = None
        for _ in range(6):
            rel = service.apply_interaction("c1", "__user__", sentiment=1.0)
        index_before = STAGES.index(rel.stage)
        rel = service.apply_interaction("c1", "__user__", sentiment=-1.0)
        assert STAGES.index(rel.stage) == index_before - 1


class TestDirectionality:
    def test_a_to_b_differs_from_b_to_a(self, service):
        """关系是有方向的（ADR-04）。"""
        service.apply_interaction("c1", "c2", sentiment=1.0)
        service.apply_interaction("c2", "c1", sentiment=-1.0)
        forward = service.get("c1", "c2")
        backward = service.get("c2", "c1")
        assert forward.affinity > 0
        assert backward.affinity < 0

    def test_list_for_includes_both_directions(self, service):
        service.apply_interaction("c1", "c2", sentiment=0.5)
        service.apply_interaction("c3", "c1", sentiment=0.5)
        ids = {rel.id for rel in service.list_for("c1")}
        assert len(ids) == 2

    def test_list_for_user_sentinel_lists_all_character_relations(self, service):
        service.apply_interaction("c1", USER_SENTINEL_ID, sentiment=0.5)
        service.apply_interaction("c2", USER_SENTINEL_ID, sentiment=0.5)
        assert len(service.list_for(USER_SENTINEL_ID)) == 2

    def test_list_for_empty(self, service):
        assert service.list_for("nobody") == []


class TestGet:
    def test_get_missing_returns_default_relation(self, service):
        rel = service.get("c1", "c2")
        assert rel.affinity == 0.0
        assert rel.trust == 0.5
        assert rel.stage == "stranger"

    def test_get_missing_does_not_persist(self, service):
        service.get("c1", "c2")
        assert service.list_for("c1") == []

    def test_get_with_user_helper(self, service):
        service.apply_interaction("c1", USER_SENTINEL_ID, sentiment=1.0)
        assert service.get_with_user("c1").affinity == pytest.approx(0.05)


class TestPersistence:
    def test_relation_is_stored(self, service):
        rel = service.apply_interaction("c1", "c2", sentiment=1.0)
        stored = service.get("c1", "c2")
        assert stored.id == rel.id
        assert stored.affinity == pytest.approx(rel.affinity)

    def test_last_interaction_at_updated(self, service):
        rel = service.apply_interaction("c1", "c2", sentiment=1.0)
        assert rel.last_interaction
        assert rel.interactions == 1


class TestSentiment:
    def test_positive_text(self):
        assert estimate_sentiment("今天太开心了，谢谢你陪我") > 0

    def test_negative_text(self):
        assert estimate_sentiment("我好难过，你根本不在乎我") < 0

    def test_neutral_text(self):
        assert estimate_sentiment("今天周三") == 0.0

    def test_empty_text(self):
        assert estimate_sentiment("") == 0.0
        assert estimate_sentiment("   ") == 0.0

    def test_deterministic(self):
        text = "我很喜欢你，今天特别开心"
        assert estimate_sentiment(text) == estimate_sentiment(text)

    def test_range_clamped(self):
        assert -1.0 <= estimate_sentiment("好" * 100) <= 1.0
        assert -1.0 <= estimate_sentiment("不好" * 100) <= 1.0

    def test_negation_flips_positive_word(self):
        """否定前缀翻转符号："喜欢" vs "不喜欢"。"""
        assert estimate_sentiment("我喜欢") > 0
        assert estimate_sentiment("我不喜欢") < 0

    def test_english_words(self):
        assert estimate_sentiment("I love this, thank you") > 0
        assert estimate_sentiment("I hate this, so sad") < 0

    def test_service_exposes_estimate_sentiment(self, service):
        assert service.estimate_sentiment("我很开心") > 0


class TestFactory:
    def test_factory_zero_arg_callable(self):
        """注册表以 factory() 零参调用（runtime.registry 约定）。"""
        svc = create_relationship_service()
        assert isinstance(svc, RelationshipService)

    def test_factory_with_explicit_repository(self):
        repo = InMemoryRelationshipRepository()
        svc = create_relationship_service(repository=repo)
        svc.apply_interaction("c1", "c2", sentiment=1.0)
        assert repo.get("c1", "c2") is not None

    def test_factory_prefer_sqlite_false_uses_memory(self):
        svc = create_relationship_service(prefer_sqlite=False)
        assert isinstance(svc, RelationshipService)

    def test_service_does_not_depend_on_chat_service(self):
        """依赖方向是 chat → relationship，反向不得存在。"""
        import pathlib

        source = (
            pathlib.Path(__file__).resolve().parents[2]
            / "src"
            / "nexus_ai"
            / "services"
            / "relationship"
        )
        for path in source.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            assert "services.chat" not in text
            assert "from nexus_ai.services.chat" not in text
