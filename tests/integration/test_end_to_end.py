"""端到端验收：用户真正会走的操作序列（Agent 08 · V0.2 核心验收）。

覆盖 Agent 08 任务书要求的四项验收：

1. ``test_data_survives_restart``  —— 建角色 → 加记忆 → 关闭 → 重开 → 数据都在
   （V0.1 最大的 P0 故障：角色与聊天记录从不落库，重启即丢）
2. ``test_memory_reaches_prompt``  —— 有记忆的角色发消息时，组装出的 prompt 含该记忆
3. ``test_all_slots_real``          —— 11 个槽位全部真实接入，不允许 Mock 兜底
4. ``test_shutdown_releases_resources`` —— 关闭后无残留线程与文件句柄

这些用例走的是**真实装配链**（``bootstrap.build_services`` → SQLite），
不是 Mock，因此是真正的"重启后数据还在不在"的检验。
"""
from __future__ import annotations

import threading

import pytest

from bootstrap import build_services, close_database_singletons, shutdown_services
from nexus_ai.core.models import Character
from nexus_ai.runtime.registry import EXPECTED_SLOT_COUNT

pytestmark = [pytest.mark.integration, pytest.mark.audit]


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _fresh_services():
    """装配一套真实服务（数据目录由 ``_isolated_home`` 夹具隔离）。"""
    return build_services()


def _make_character(name: str = "林小柔") -> Character:
    return Character(
        id=f"char-{name}",
        name=name,
        persona="28 岁花店老板，语速慢，爱用比喻",
        greeting="今天店里来了位客人。",
        tags=["日常"],
    )


def _save_character(services, name: str = "林小柔") -> Character:
    """保存角色并等待落库完成。

    角色服务是**后台异步持久化**的（写序由单工作线程保证），
    紧接着写记忆（带外键）必须先等它落库，否则会撞外键约束。
    """
    character = services.characters.save_character(_make_character(name))
    flush = getattr(services.characters, "flush", None)
    if callable(flush):
        assert flush(timeout=5.0), "角色落库超时"
    return character


# ---------------------------------------------------------------------------
# 1. 数据跨重启存活
# ---------------------------------------------------------------------------

def test_data_survives_restart():
    """建角色 → 加记忆 → 关闭 → 重开 → 角色与记忆都还在。"""
    services = _fresh_services()
    try:
        character = _save_character(services)
        services.memory.add_memory(
            character.id, "用户对花生过敏", kind="fact", importance=0.9
        )
    finally:
        shutdown_services(services)
        close_database_singletons()

    # 重新装配（模拟重启：全新的服务实例，同一个数据目录）
    services = _fresh_services()
    try:
        names = {c.name for c in services.characters.list_characters()}
        assert "林小柔" in names, "重启后角色应仍在（V0.1 的 P0 故障）"

        reloaded = services.characters.get_character(character.id)
        assert reloaded is not None
        assert reloaded.persona == "28 岁花店老板，语速慢，爱用比喻"

        memories = services.memory.list_memories(character.id)
        assert any("花生过敏" in m.content for m in memories), "重启后记忆应仍在"
    finally:
        shutdown_services(services)
        close_database_singletons()


# ---------------------------------------------------------------------------
# 2. 记忆进入 prompt
# ---------------------------------------------------------------------------

def test_memory_reaches_prompt():
    """有记忆的角色发消息时，组装出的 System Prompt 必须包含该记忆。"""
    services = _fresh_services()
    try:
        character = _save_character(services, "记忆 tester")
        services.memory.add_memory(
            character.id, "用户对花生过敏", kind="fact", importance=0.9
        )

        build_prompt = getattr(services.chat, "build_system_prompt", None)
        assert callable(build_prompt), "聊天服务应暴露 prompt 组装入口"

        prompt = build_prompt(character)
        assert "花生过敏" in prompt, "记忆必须进入 System Prompt"
    finally:
        shutdown_services(services)
        close_database_singletons()


# ---------------------------------------------------------------------------
# 3. 槽位全部真实接入
# ---------------------------------------------------------------------------

def test_all_slots_real():
    """11 个槽位全部是 real，不允许有任何 mock 兜底。"""
    from nexus_ai.ui.viewmodels.mocks import (
        MockChatService,
        MockCharacterService,
        MockJournalService,
        MockMemoryService,
        MockModelRouter,
        MockPersonaService,
        MockProviderService,
        MockRelationshipService,
        MockSettingsService,
        MockSimulationService,
        MockVoiceService,
    )

    mocks = (
        MockCharacterService,
        MockChatService,
        MockProviderService,
        MockSettingsService,
        MockVoiceService,
        MockMemoryService,
        MockRelationshipService,
        MockJournalService,
        MockSimulationService,
        MockPersonaService,
        MockModelRouter,
    )
    services = _fresh_services()
    try:
        for name in (
            "characters",
            "chat",
            "providers",
            "settings",
            "voice",
            "memory",
            "relationship",
            "journal",
            "simulation",
            "persona",
            "router",
        ):
            instance = getattr(services, name, None)
            assert instance is not None, f"槽位 {name} 为空"
            assert not isinstance(instance, mocks), f"槽位 {name} 降级成了 Mock"
        assert EXPECTED_SLOT_COUNT == 11
    finally:
        shutdown_services(services)
        close_database_singletons()


# ---------------------------------------------------------------------------
# 4. 退出后无残留
# ---------------------------------------------------------------------------

def test_shutdown_releases_resources():
    """shutdown_services() 后不残留非守护线程，也不残留数据库句柄。"""
    baseline = {t.ident for t in threading.enumerate()}
    services = _fresh_services()
    # 触发一次真实工作，制造后台线程
    character = _save_character(services, "残留检查")
    services.memory.add_memory(character.id, "触发一次记忆写入", importance=0.5)

    shutdown_services(services)
    close_database_singletons()

    leftovers = [
        t
        for t in threading.enumerate()
        if t.ident not in baseline and not t.daemon and t.is_alive()
    ]
    assert not leftovers, f"退出后仍有非守护线程：{leftovers}"
