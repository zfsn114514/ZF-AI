"""PersonaCompiler 测试：区块结构、确定性、记忆预算、禁忌与关系映射。"""
from __future__ import annotations

import pytest

from nexus_ai.core.models import Character, Memory
from nexus_ai.services.characters.persona import (
    PersonaCompiler,
    PersonaSpec,
    PromptContext,
    describe_relationship,
    estimate_tokens,
)

pytestmark = pytest.mark.audit

SECTIONS = (
    "【身份与背景】",
    "【说话风格】",
    "【记忆】",
    "【对用户的态度】",
    "【当前情境】",
    "【输出约束】",
)


def make_ctx(**overrides) -> PromptContext:
    base = dict(
        character=Character(id="c1", name="林小柔"),
        persona=PersonaSpec(
            identity="28岁花店老板",
            background="在老城开了一间花店",
            speech_style="语速慢，爱用比喻",
            values=("客人的心情",),
            taboos=("家人去世",),
            quirks=("喜欢先递上一杯热饮",),
        ),
        memories=(
            Memory(
                id="m1",
                character_id="c1",
                content="用户对花生过敏",
                kind="fact",
                importance=0.9,
            ),
        ),
        relationship=None,
        virtual_now="2026-11-21T09:00:00+00:00",
    )
    base.update(overrides)
    return PromptContext(**base)


class TestStructure:
    def test_six_sections_in_fixed_order(self):
        prompt = PersonaCompiler().compile(make_ctx())
        positions = [prompt.index(section) for section in SECTIONS]
        assert positions == sorted(positions), "区块顺序必须固定"
        for section in SECTIONS:
            assert section in prompt

    def test_sections_present_even_when_context_empty(self):
        """上下文全空时仍保留 6 个区块（结构稳定）。"""
        ctx = PromptContext(
            character=Character(id="c1", name="空"),
            persona=PersonaSpec(),
            memories=(),
            relationship=None,
            virtual_now="",
        )
        prompt = PersonaCompiler().compile(ctx)
        for section in SECTIONS:
            assert section in prompt

    def test_memory_one_line_per_item_with_kind_marker(self):
        ctx = make_ctx(
            memories=(
                Memory(id="m1", character_id="c1", content="用户喜欢咖啡", kind="preference", importance=0.8),
                Memory(id="m2", character_id="c1", content="用户养了一只猫", kind="fact", importance=0.6),
            )
        )
        prompt = PersonaCompiler().compile(ctx)
        assert "- [偏好] 用户喜欢咖啡" in prompt
        assert "- [事实] 用户养了一只猫" in prompt

    def test_relationship_none_uses_polite_default(self):
        prompt = PersonaCompiler().compile(make_ctx(relationship=None))
        assert "尚未建立" in prompt

    def test_output_constraints_include_no_ai_disclosure(self):
        prompt = PersonaCompiler().compile(make_ctx())
        assert "绝不自称 AI" in prompt
        assert "始终使用中文" in prompt


class TestDeterminism:
    def test_same_context_compiles_identically(self):
        compiler = PersonaCompiler()
        ctx = make_ctx()
        assert compiler.compile(ctx) == compiler.compile(ctx)

    def test_different_compiler_instances_same_output(self):
        ctx = make_ctx()
        assert PersonaCompiler().compile(ctx) == PersonaCompiler().compile(ctx)

    def test_output_does_not_depend_on_wall_clock(self):
        """编译结果不含当前时间（虚拟时间来自上下文）。"""
        prompt = PersonaCompiler().compile(make_ctx())
        assert "2026-11-21T09:00:00+00:00" in prompt


class TestTaboos:
    def test_taboos_compiled_as_negative_constraint(self):
        prompt = PersonaCompiler().compile(make_ctx())
        assert "绝不主动提及" in prompt
        assert "家人去世" in prompt

    def test_no_taboos_no_negative_constraint(self):
        ctx = make_ctx(persona=PersonaSpec(identity="普通角色"))
        prompt = PersonaCompiler().compile(ctx)
        assert "绝不主动提及" not in prompt


class TestMemoryBudget:
    def test_excess_memories_dropped_from_least_important(self):
        """超预算时从最不重要的开始丢弃（保留重要前缀）。"""
        memories = tuple(
            Memory(
                id=f"m{i}",
                character_id="c1",
                content=f"记忆内容{'一' * 40}{i}",
                kind="fact",
                importance=i / 10.0,
            )
            for i in range(1, 6)
        )
        ctx = make_ctx(memories=memories)
        prompt = PersonaCompiler().compile(ctx, max_tokens=200)
        # 最重要的（importance 0.5，即 i=5）必须保留
        assert f"记忆内容{'一' * 40}5" in prompt
        # 最不重要的（importance 0.1，即 i=1）必须被丢弃
        assert f"记忆内容{'一' * 40}1" not in prompt

    def test_memories_not_string_truncated(self):
        """丢弃是整条丢弃，不是把字符串截断成半句。"""
        long_memory = Memory(
            id="m1",
            character_id="c1",
            content="用户曾经养过一只叫豆豆的橘猫，后来因为搬家送给了邻居",
            kind="fact",
            importance=0.5,
        )
        ctx = make_ctx(memories=(long_memory,))
        prompt = PersonaCompiler().compile(ctx, max_tokens=1000)
        assert "用户曾经养过一只叫豆豆的橘猫，后来因为搬家送给了邻居" in prompt

    def test_all_memories_dropped_when_budget_tiny(self):
        ctx = make_ctx(
            memories=(
                Memory(id="m1", character_id="c1", content="记忆甲", kind="fact", importance=0.9),
            )
        )
        prompt = PersonaCompiler().compile(ctx, max_tokens=1)
        assert "- [事实] 记忆甲" not in prompt
        assert "【记忆】" in prompt  # 区块仍在

    def test_memories_sorted_by_importance_desc(self):
        ctx = make_ctx(
            memories=(
                Memory(id="low", character_id="c1", content="低重要记忆", kind="fact", importance=0.1),
                Memory(id="high", character_id="c1", content="高重要记忆", kind="fact", importance=0.9),
            )
        )
        prompt = PersonaCompiler().compile(ctx, max_tokens=1000)
        assert prompt.index("高重要记忆") < prompt.index("低重要记忆")


class TestRelationshipMapping:
    def test_close_stage_friendly_phrasing(self):
        from nexus_ai.services.relationship.types import Relationship

        rel = Relationship(
            id="r1",
            from_character_id="c1",
            to_character_id="__user__",
            affinity=0.75,
            trust=0.6,
            stage="close",
        )
        prompt = PersonaCompiler().compile(make_ctx(relationship=rel))
        assert "相当熟悉" in prompt
        assert "随意亲昵" in prompt

    def test_intimate_stage(self):
        from nexus_ai.services.relationship.types import Relationship

        rel = Relationship(
            id="r1",
            from_character_id="c1",
            to_character_id="__user__",
            affinity=0.9,
            trust=0.8,
            stage="intimate",
        )
        assert "极其亲近" in describe_relationship(rel)

    def test_hostile_relationship_keeps_distance(self):
        from nexus_ai.services.relationship.types import Relationship

        rel = Relationship(
            id="r1",
            from_character_id="c1",
            to_character_id="__user__",
            affinity=-0.6,
            trust=0.2,
            stage="stranger",
        )
        text = describe_relationship(rel)
        assert "疏远" in text
        assert "谨慎" in text

    def test_low_trust_adds_caution(self):
        from nexus_ai.services.relationship.types import Relationship

        rel = Relationship(
            id="r1",
            from_character_id="c1",
            to_character_id="__user__",
            affinity=0.3,
            trust=0.1,
            stage="friend",
        )
        assert "谨慎" in describe_relationship(rel)

    def test_high_trust_allows_sharing(self):
        from nexus_ai.services.relationship.types import Relationship

        rel = Relationship(
            id="r1",
            from_character_id="c1",
            to_character_id="__user__",
            affinity=0.3,
            trust=0.9,
            stage="friend",
        )
        assert "信任" in describe_relationship(rel)


class TestTokenEstimate:
    def test_chinese_one_char_one_token(self):
        assert estimate_tokens("你好世界") == 4

    def test_english_roughly_four_chars_per_token(self):
        assert estimate_tokens("abcdefgh") == 2

    def test_empty_is_zero(self):
        assert estimate_tokens("") == 0

    def test_compiler_exposes_estimate(self):
        assert PersonaCompiler().estimate_tokens("你好") == 2


class TestNoProviderLeak:
    def test_prompt_contains_no_model_or_provider_names(self):
        """人格与供应商解耦（ADR-01）：提示词不得出现模型/Provider 信息。"""
        prompt = PersonaCompiler().compile(make_ctx()).lower()
        for forbidden in ("gpt", "llama", "openai", "ollama", "lm studio", "provider", "model_id"):
            assert forbidden not in prompt
