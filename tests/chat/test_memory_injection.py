"""记忆注入规则测试（V2 核心验收）。"""
import pytest

from nexus_ai.core.models import Character, Memory
from nexus_ai.services.chat.memory_context import (
    DEFAULT_MEMORY_INJECT_MAX_ITEMS,
    KIND_LABELS,
    MIN_INJECT_IMPORTANCE,
    ContextAssembler,
    build_memory_section,
)


def _mem(content: str, importance: float = 0.5, kind: str = "fact") -> Memory:
    return Memory(
        id=content[:8],
        character_id="c1",
        content=content,
        kind=kind,
        importance=importance,
    )


class _MemoryService:
    def __init__(self, memories):
        self._memories = memories

    def list_memories(self, character_id, kind=None):
        return list(self._memories)


class _BrokenMemoryService:
    def list_memories(self, character_id, kind=None):
        raise RuntimeError("数据库炸了")


class _Settings:
    def __init__(self, values):
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)


# ---------------------------------------------------------------------------
# 记忆小节编译
# ---------------------------------------------------------------------------
def test_memories_sorted_by_importance_desc():
    section = build_memory_section(
        [
            _mem("低分记忆", 0.4),
            _mem("高分记忆", 0.9),
            _mem("中分记忆", 0.6),
        ]
    )
    lines = section.splitlines()[1:]
    assert lines[0].endswith("高分记忆")
    assert lines[1].endswith("中分记忆")
    assert lines[2].endswith("低分记忆")


def test_low_importance_memory_not_injected():
    section = build_memory_section(
        [_mem("该记住的", 0.8), _mem("噪音记忆", MIN_INJECT_IMPORTANCE - 0.05)]
    )
    assert "该记住的" in section
    assert "噪音记忆" not in section


def test_importance_below_threshold_excluded_even_if_high_rank():
    section = build_memory_section([_mem("几乎不要紧", 0.29)])
    assert section == ""


def test_max_items_limit():
    memories = [_mem(f"记忆{i}", 0.9 - i * 0.01) for i in range(20)]
    section = build_memory_section(memories, max_items=3)
    assert len(section.splitlines()) == 4  # 标题 + 3 条
    assert "记忆0" in section and "记忆3" not in section


def test_default_max_items_is_eight():
    memories = [_mem(f"记忆{i}", 0.9) for i in range(20)]
    section = build_memory_section(memories)
    assert len(section.splitlines()) - 1 == DEFAULT_MEMORY_INJECT_MAX_ITEMS


def test_budget_drops_tail_without_truncating_single_memory():
    long_text = "很长的一条记忆" * 20  # 140 字
    section = build_memory_section(
        [_mem("第一条", 0.9), _mem(long_text, 0.8), _mem("第三条", 0.7)],
        budget_tokens=20,  # 20 * 1.5 = 30 字符预算
    )
    lines = section.splitlines()[1:]
    # 第一条放得下，第二条放不下 → 从尾部丢，第二条保持完整不被截断
    assert len(lines) == 1
    assert "第一条" in lines[0]
    assert long_text not in section


def test_budget_never_truncates_memory_string():
    text = "长" * 200
    section = build_memory_section([_mem(text, 0.9)], budget_tokens=1000)
    assert text in section


def test_memory_line_format_uses_chinese_kind_label():
    section = build_memory_section([_mem("用户对花生过敏", 0.9, kind="preference")])
    assert "- [偏好] 用户对花生过敏" in section
    assert KIND_LABELS["preference"] == "偏好"


def test_no_memory_section_when_empty():
    assert build_memory_section([]) == ""
    assert build_memory_section(None) == ""


# ---------------------------------------------------------------------------
# ContextAssembler 降级与组合
# ---------------------------------------------------------------------------
def _character() -> Character:
    return Character(id="c1", name="林小柔", persona="温柔的治愈系伙伴")


def test_assembler_injects_memory_section():
    assembler = ContextAssembler(
        memory_service=_MemoryService([_mem("用户喜欢喝拿铁", 0.9, kind="preference")])
    )
    content = assembler.build_system_content(_character())
    assert "【关于用户的记忆】" in content
    assert "- [偏好] 用户喜欢喝拿铁" in content
    assert "温柔的治愈系伙伴" in content  # 人格骨架仍在


def test_assembler_omits_memory_header_when_no_memories():
    assembler = ContextAssembler(memory_service=_MemoryService([]))
    content = assembler.build_system_content(_character())
    assert "记忆" not in content
    assert "【关于用户的记忆】" not in content


def test_assembler_degrades_when_memory_service_raises():
    assembler = ContextAssembler(memory_service=_BrokenMemoryService())
    content = assembler.build_system_content(_character())  # 不抛异常
    assert "温柔的治愈系伙伴" in content
    assert "【关于用户的记忆】" not in content


def test_assembler_without_any_dependency_still_works():
    assembler = ContextAssembler()
    content = assembler.build_system_content(_character())
    assert content


class _Relationship:
    def get_relationship(self, character_id, user_id):
        return {"stage": "熟人", "affinity": "0.62", "notes": "聊过几次"}


def test_assembler_injects_relationship_section():
    assembler = ContextAssembler(relationship_service=_Relationship())
    content = assembler.build_system_content(_character())
    assert "【与用户的关系】" in content
    assert "熟人" in content


class _BrokenRelationship:
    def get_relationship(self, character_id, user_id):
        raise RuntimeError("关系库不可用")


def test_assembler_degrades_when_relationship_raises():
    assembler = ContextAssembler(relationship_service=_BrokenRelationship())
    content = assembler.build_system_content(_character())
    assert "【与用户的关系】" not in content


class _PersonaCompiler:
    def compile(self, character_id, character):
        return f"【编译人格】{character.name}：{character.persona}"


def test_assembler_uses_persona_compiler_when_available():
    assembler = ContextAssembler(persona_compiler=_PersonaCompiler())
    content = assembler.build_system_content(_character())
    assert "【编译人格】" in content


class _BrokenPersonaCompiler:
    def compile(self, character_id, character):
        raise RuntimeError("编译器炸了")


def test_assembler_degrades_when_persona_compiler_raises():
    assembler = ContextAssembler(persona_compiler=_BrokenPersonaCompiler())
    content = assembler.build_system_content(_character())
    assert "温柔的治愈系伙伴" in content


def test_settings_override_budget_and_max_items():
    settings = _Settings(
        {"memory.inject_budget_tokens": 20, "memory.inject_max_items": 1}
    )
    assembler = ContextAssembler(
        memory_service=_MemoryService(
            [_mem("记忆甲", 0.9), _mem("记忆乙", 0.85)]
        ),
        settings=settings,
    )
    assert assembler.max_items == 1
    assert assembler.budget_tokens == 20
    content = assembler.build_system_content(_character())
    assert "记忆甲" in content
    assert "记忆乙" not in content


def test_settings_defaults_when_service_missing():
    assembler = ContextAssembler()
    assert assembler.max_items == DEFAULT_MEMORY_INJECT_MAX_ITEMS
    assert assembler.auto_extract is True
    assert assembler.history_turns == 10
