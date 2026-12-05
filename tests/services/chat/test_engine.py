"""engine.py 单元测试：system prompt 拼装与上下文窗口管理。"""
from nexus_ai.services.chat.engine import (
    DEFAULT_MAX_ROUNDS,
    build_chat_payload_messages,
    build_system_prompt,
    truncate_history,
)
from nexus_ai.ui.viewmodels.interfaces import Character, ChatMessage


def _msg(role: str, content: str) -> ChatMessage:
    return ChatMessage(id=role + content[:4], role=role, content=content)


def test_system_prompt_injects_persona_and_name():
    ch = Character(id="c1", name="林小柔", persona="温柔的治愈系伙伴。")
    prompt = build_system_prompt(ch)
    assert "林小柔" in prompt
    assert "温柔的治愈系伙伴" in prompt
    # 引擎本身不硬编码人格：角色为空时退化为中性提示
    assert build_system_prompt(None) != prompt


def test_system_prompt_contains_scene_and_extra():
    ch = Character(id="c1", name="A", persona="X")
    prompt = build_system_prompt(ch, scene="咖啡馆", extra_instructions="保持简短")
    assert "咖啡馆" in prompt and "保持简短" in prompt


def test_truncate_keeps_system_and_recent_rounds():
    history: list[ChatMessage] = [_msg("system", "系统配置")]
    for i in range(DEFAULT_MAX_ROUNDS + 5):  # 15 轮
        history.append(_msg("user", f"u{i}"))
        history.append(_msg("assistant", f"a{i}"))
    kept = truncate_history(history, max_rounds=4)
    # system 无条件保留
    assert kept[0].role == "system"
    # 只保留最近 4 轮 → 8 条非 system 消息
    non_system = [m for m in kept if m.role != "system"]
    assert len(non_system) == 8
    assert non_system[0].content == "u11"
    assert non_system[-1].content == "a14"
    # 首条非 system 必须是 user
    assert non_system[0].role == "user"


def test_truncate_respects_char_budget():
    history = [_msg("user", "长" * 100), _msg("assistant", "答" * 100)] * 6
    kept = truncate_history(history, max_rounds=10, max_chars=500)
    assert 1 <= len(kept) <= 12
    assert kept[0].role == "user"


def test_truncate_does_not_mutate_input():
    history = [_msg("user", "hi"), _msg("assistant", "yo")]
    snapshot = [m.id for m in history]
    truncate_history(history, max_rounds=1)
    assert [m.id for m in history] == snapshot


def test_payload_messages_shape():
    ch = Character(id="c1", name="A", persona="P", greeting="G")
    history = [_msg("user", "旧问题"), _msg("assistant", "旧回答")]
    messages = build_chat_payload_messages(ch, history, "新问题")
    assert messages[0]["role"] == "system"
    assert "P" in messages[0]["content"]
    # greeting 作为一次性 system 注记出现
    assert any(m["role"] == "system" and "G" in m["content"] for m in messages)
    # 历史与最终 user 消息都在
    roles = [m["role"] for m in messages]
    assert "旧问题" in " ".join(m["content"] for m in messages)
    assert messages[-1] == {"role": "user", "content": "新问题"}


def test_payload_drops_empty_content_messages():
    messages = build_chat_payload_messages(
        None, [_msg("assistant", "   ")], "hello"
    )
    contents = [m["content"] for m in messages]
    assert "   " not in contents


def test_payload_contains_exactly_one_system_message():
    """**只能有一条 system 消息**。

    llama.cpp / LM Studio / Ollama / vLLM 的 chat template 只处理一条
    system；发两条会让模板渲染失败，服务端直接返回 500，
    界面上一条字都出不来（真实故障：林小柔 + 开场白 = 两条 system）。
    """
    ch = Character(id="c1", name="A", persona="P", greeting="G")
    history = [
        _msg("system", "历史里的系统段"),
        _msg("user", "旧问题"),
        _msg("assistant", "旧回答"),
    ]
    messages = build_chat_payload_messages(ch, history, "新问题")
    system_msgs = [m for m in messages if m["role"] == "system"]
    assert len(system_msgs) == 1, f"system 消息应合并为一条，实际 {len(system_msgs)} 条"
    content = system_msgs[0]["content"]
    # 人格、开场白、历史 system 段都要在同一条里
    assert "P" in content and "G" in content and "历史里的系统段" in content
    # 顺序：system 在最前，最后一条是当前 user
    assert messages[0]["role"] == "system"
    assert messages[-1] == {"role": "user", "content": "新问题"}


def test_payload_single_system_without_greeting():
    """没有开场白、也没有历史 system 段时，也只有一条 system。"""
    ch = Character(id="c1", name="A", persona="P")
    messages = build_chat_payload_messages(ch, [], "你好")
    assert len([m for m in messages if m["role"] == "system"]) == 1
