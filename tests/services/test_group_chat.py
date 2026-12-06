"""群聊编排单元测试：建群校验、场记解析、点名与多人接话、静默。"""
from __future__ import annotations

import threading

import pytest

from nexus_ai.core.models import Character
from nexus_ai.db.repositories import InMemoryGroupChatRepository
from nexus_ai.services.groupchat import GroupChatService


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class FakeCharacters:
    def __init__(self, characters):
        self._characters = list(characters)

    def list_characters(self):
        return list(self._characters)


class FakeChat:
    """按顺序吐出「场记判定」和「成员发言」，并记录每次调用的上下文。"""

    def __init__(self, directors=(), replies=(), repository=None):
        self.group_repository = repository
        self.directors = list(directors)
        self.replies = list(replies)
        self.calls = []

    def compose_system_content(self, character, *, extra_instructions=""):
        return f"你是{character.name}。{extra_instructions}"

    def stream_completion(
        self,
        character_id,
        messages,
        *,
        on_chunk=None,
        on_thinking=None,
        cancel_check=None,
        max_tokens=None,
        temperature=None,
    ):
        self.calls.append({"character_id": character_id, "messages": messages})
        is_director = any("场记" in str(m.get("content", "")) for m in messages if m.get("role") == "system")
        queue = self.directors if is_director else self.replies
        if queue:
            text = queue.pop(0)
        else:
            # 场记没话说就当作"模型没响应"，成员没台词则视为不想开口
            text = "" if is_director else "……"
        if on_chunk is not None and text:
            for char in text:
                on_chunk(char)
        return text


def make_characters(*names):
    return [
        Character(id=f"c-{index}", name=name, persona=f"{name}的性格设定")
        for index, name in enumerate(names)
    ]


def make_service(characters, *, directors=(), replies=(), max_turns=4):
    repository = InMemoryGroupChatRepository()
    chat = FakeChat(directors=directors, replies=replies, repository=repository)
    service = GroupChatService(
        chat=chat,
        characters=FakeCharacters(characters),
        settings=FakeSettings({"group.max_turns": max_turns}),
        repository=repository,
    )
    return service, chat, repository


def run_turn(service, group_id, text):
    events = []
    finished = threading.Event()

    def emit(kind, payload):
        events.append((kind, payload))
        if kind in ("done", "error"):
            finished.set()

    service.start_turn(group_id, text, emit)
    assert finished.wait(10), "群聊回合没有在 10 秒内结束"
    return events


def test_create_group_requires_two_members():
    service, _, _ = make_service(make_characters("甲", "乙"))
    with pytest.raises(ValueError):
        service.create_group("太小的群", ["c-0"])
    with pytest.raises(ValueError):
        service.create_group("不存在的成员", ["c-0", "missing"])


def test_create_group_dedupes_members():
    service, _, _ = make_service(make_characters("甲", "乙", "丙"))
    group = service.create_group("三人行", ["c-0", "c-0", "c-1"])
    assert group["member_ids"] == ["c-0", "c-1"]
    assert [m["name"] for m in group["members"]] == ["甲", "乙"]


def test_parse_names_accepts_json_and_plain_text():
    roster = make_characters("小白", "白桃", "Z酱")
    assert [c.name for c in GroupChatService._parse_names('{"speakers":["白桃"]}', roster)] == ["白桃"]
    assert GroupChatService._parse_names('{"speakers":[]}', roster) == []
    # 模型没按 JSON 输出时，按名字出现的先后兜底
    assert [c.name for c in GroupChatService._parse_names("白桃和Z酱都想说", roster)] == ["白桃", "Z酱"]


def test_mentioned_matches_plain_name():
    roster = make_characters("小白", "白桃")
    assert [c.name for c in GroupChatService._mentioned("白桃，你怎么看？", roster)] == ["白桃"]
    assert [c.name for c in GroupChatService._mentioned("大家晚上好", roster)] == []


def test_turn_lets_one_member_start_and_others_join():
    characters = make_characters("小白", "白桃")
    service, chat, repository = make_service(
        characters,
        directors=['{"speakers":["小白"]}', '{"speakers":[]}'],
        replies=["白桃，你觉得呢？", "我觉得挺好呀。"],
        max_turns=3,
    )
    group = service.create_group("深夜茶馆", ["c-0", "c-1"])
    events = run_turn(service, group["id"], "晚上好")

    kinds = [kind for kind, _ in events]
    assert kinds[0] == "user_message"
    assert kinds.count("speaker_start") == 2   # 小白开场，白桃被点名接话
    assert kinds.count("message") == 2
    assert "idle" not in kinds

    messages = repository.list_messages(group["id"])
    assert [m["speaker_name"] for m in messages if m["role"] == "assistant"] == ["小白", "白桃"]

    # 白桃那句是看到小白的点名之后才生成的
    second_call = chat.calls[-1]
    context = "\n".join(str(m.get("content", "")) for m in second_call["messages"])
    assert "小白：白桃，你觉得呢？" in context


def test_turn_stays_silent_when_nobody_wants_to_reply():
    characters = make_characters("小白", "白桃")
    service, _, repository = make_service(
        characters, directors=['{"speakers":[]}'], replies=["不应该被用到"]
    )
    group = service.create_group("安静群", ["c-0", "c-1"])
    events = run_turn(service, group["id"], "随便说说")

    kinds = [kind for kind, _ in events]
    assert "idle" in kinds
    assert "message" not in kinds
    messages = repository.list_messages(group["id"])
    assert [m["role"] for m in messages] == ["user"]


def test_turn_falls_back_when_director_model_is_unavailable():
    characters = make_characters("小白", "白桃")
    service, _, repository = make_service(
        characters, directors=[], replies=["我先说一句。"]
    )
    group = service.create_group("兜底群", ["c-0", "c-1"])
    events = run_turn(service, group["id"], "在吗")

    kinds = [kind for kind, _ in events]
    # 场记没有输出时至少有一位成员应一声，避免"发了消息群里毫无反应"
    assert kinds.count("message") == 1
    assert repository.list_messages(group["id"])[-1]["role"] == "assistant"


def test_repository_is_shared_and_decorated():
    service, _, _ = make_service(make_characters("甲", "乙"))
    group = service.create_group("小群", ["c-0", "c-1"])
    groups = service.list_groups()
    assert [g["id"] for g in groups] == [group["id"]]
    assert groups[0]["members"][0]["name"] == "甲"
    assert groups[0]["last_message"] is None
